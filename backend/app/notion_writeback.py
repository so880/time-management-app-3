"""Notion への完了の書き戻し（ステータス「完了」だけ）。notion_sync から分けた（2026-11-08）。

- アプリで Notion の項目が完了（進捗が100%未満→100%）になったら、その操作のトランザクションの中で
  書き戻し待ち（settings の notion_writeback）に足す：note_progress。進捗を変える処理は
  services.assignments.set_progress を通す（ルーレットの振り返り・一覧・起動画面・必須のチェック・スマホの課題メモ）。
  取り込み（notion_sync.apply_tasks）は Notion に合わせるだけなので、ここを通さない（書き戻さない）
- 足した操作が commit されたら、裏で1回送る（そのセッションの after_commit に1回だけ登録する。
  すべてのセッションにかかるフックは使わない）。送れなければ待ちに残し、間隔をあけて
  （RETRY_BASE_SEC から失敗のたびに倍・最大 RETRY_MAX_SEC）writeback_loop が送り直す
- 送る先はページ ID（assignments.external_id）だけで決める。名前では探さない
- 送る内容は writeback_payload() だけ（ステータス以外は書かない）。アプリで完了を取り消しても Notion には書かない
- flush_writeback は自分のセッションで動く（呼び出し側のトランザクションを commit しない）
"""
import json
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from . import clock, crud, loops, models, notion_client
from .database import SessionLocal
from .notion_mapping import STATUS_DONE, TASK_PROPS

logger = logging.getLogger(__name__)

WRITEBACK_KEY = "notion_writeback"       # 完了の書き戻し {queue: [...], log: [...]}
WRITEBACK_MAX_TRIES = 50     # これだけ失敗したら諦めて記録に残す
WRITEBACK_LOG_KEEP = 30
RETRY_BASE_SEC = 60          # 送れなかったときの次の試行までの間隔（失敗のたびに倍。最大 RETRY_MAX_SEC）
RETRY_MAX_SEC = 3600
LOOP_SEC = 60                # 送り直しの確認の間隔
# 完了したらすぐ裏で書き戻すか。Notion の連携を止めたので送らない（2026-12-03 依頼者の決定 6。書き戻し待ちは settings に残るだけ）
AUTO_KICK = False

queue_lock = threading.RLock()    # 書き戻し待ち（WRITEBACK_KEY）を読み書きする処理はこれで1本ずつ


def read_queue(db: Session, fresh: bool = False) -> dict:
    """書き戻し待ち {queue, log}。fresh=True はこのセッションが前に読んだ値を使わず DB から読み直す
    （ほかのセッションが足した待ちを消さないため）"""
    if fresh:
        row = db.execute(select(models.Setting).where(models.Setting.key == WRITEBACK_KEY)
                         .execution_options(populate_existing=True)).scalars().first()
        box = json.loads(row.value) if row is not None else {}
    else:
        box = crud.get_setting(db, WRITEBACK_KEY) or {}
    box = box if isinstance(box, dict) else {}
    return {"queue": list(box.get("queue") or []), "log": list(box.get("log") or [])}


def writeback_payload() -> dict:
    """Notion に送る内容（これ以外は送らない）：「ステータス」を「完了」にするだけ"""
    return {"properties": {TASK_PROPS["status"]: {"status": {"name": STATUS_DONE}}}}


def send_done(token: str, page_id: str) -> None:
    """1ページの「ステータス」を「完了」にする（PATCH /v1/pages/{id}）"""
    notion_client._request("PATCH", f"/pages/{notion_client._norm_id(page_id)}", token, writeback_payload())


# ---------- 完了の受け付け（呼び出し側のトランザクションの中。commit は呼び出し側） ----------
def _edit_queue(db: Session, change) -> None:
    """書き戻し待ちの settings 行をこのセッションの中で書き換える（change(queue) が新しい queue を返す）"""
    with db.no_autoflush:
        row = db.get(models.Setting, WRITEBACK_KEY)
        box = json.loads(row.value) if row is not None else {}
        old = list(box.get("queue") or [])
        new = change(old)
        if new == old:
            return
        box["queue"] = new
        box.setdefault("log", [])
        text = json.dumps(box, ensure_ascii=False)
        if row is None:
            db.add(models.Setting(key=WRITEBACK_KEY, value=text))
        else:
            row.value = text


def _kick_after_commit(session: Session) -> None:
    if AUTO_KICK:
        kick_writeback(session.get_bind())


def note_progress(db: Session, asg: models.Assignment, old: int | None, new: int) -> None:
    """Notion の項目の進捗が old → new に変わったことを受け付ける（Notion の項目でなければ何もしない）。
    100% になったら書き戻し待ちに足し、commit の後に裏で送る。100% から戻したら待ちから外す"""
    if asg.source != models.SOURCE_NOTION or not asg.external_id:
        return
    pid = str(asg.external_id)
    if new >= 100 and (old is None or old < 100):
        entry = {"page_id": pid, "asg_id": asg.id, "title": (asg.title or "")[:200],
                 "queued": clock.now_str(), "tries": 0, "error": ""}
        _edit_queue(db, lambda q: q if any(x.get("page_id") == pid for x in q) else q + [entry])
        if not event.contains(db, "after_commit", _kick_after_commit):
            event.listen(db, "after_commit", _kick_after_commit, once=True)
    elif new < 100 and old is not None and old >= 100:
        _edit_queue(db, lambda q: [x for x in q if x.get("page_id") != pid])


# ---------- 送る ----------
def kick_writeback(bind=None) -> None:
    """書き戻しを裏で1回動かす（画面の操作を待たせない）"""
    def run() -> None:
        try:
            flush_writeback(bind)
        except Exception:
            logger.exception("Notion への書き戻しに失敗しました（間隔をあけて送り直します）")
    threading.Thread(target=run, daemon=True).start()


def _due(q: dict, now: datetime) -> bool:
    """送り直しの時刻になったか（失敗の回数に応じて間隔をあける）"""
    tries = int(q.get("tries") or 0)
    if tries <= 0 or not q.get("last"):
        return True
    try:
        last = datetime.strptime(str(q["last"])[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True
    wait = min(RETRY_MAX_SEC, RETRY_BASE_SEC * 2 ** (tries - 1))
    return now >= last + timedelta(seconds=wait)


def flush_writeback(bind=None, force: bool = False) -> dict:
    """書き戻し待ちを送る（自分のセッションで。呼び出し側のトランザクションには触れない）。
    bind は engine か接続（None は本体の DB）。force=True は送り直しの間隔を待たない（取り込み・「今すぐ取り込む」）。
    送れたものは記録（log。送った時刻 at つき）に移し、送れなかったものは残す。送っている間に足された待ちは消さない"""
    maker = sessionmaker(bind=bind, autoflush=False) if bind is not None else SessionLocal
    with queue_lock, maker() as db:
        token = str(crud.get_setting(db, notion_client.TOKEN_KEY) or "").strip()
        box = read_queue(db, fresh=True)
        if not token or not box["queue"]:
            return {"sent": 0, "left": len(box["queue"])}
        now = clock.now()
        sent, keep, done_pids = 0, [], set()
        for q in box["queue"]:
            pid = str(q.get("page_id") or "")
            row = db.execute(select(models.Assignment).where(models.Assignment.source == models.SOURCE_NOTION,
                                                             models.Assignment.external_id == pid)
                             ).scalars().first()
            if row is None or (row.progress or 0) < 100:
                done_pids.add(pid)
                continue   # 項目が消えた・完了を取り消した → 送らない
            if not force and not _due(q, now):
                keep.append(q)
                continue
            try:
                send_done(token, pid)
            except notion_client.NotionError as e:
                stamp = clock.now_str()
                q = {**q, "tries": int(q.get("tries") or 0) + 1, "error": str(e)[:160], "last": stamp}
                if q["tries"] >= WRITEBACK_MAX_TRIES:
                    done_pids.add(pid)
                    box["log"].append({"page_id": pid, "title": q.get("title", ""), "at": stamp, "ok": False,
                                       "error": f"諦めました（{q['tries']}回失敗）: {q['error']}"})
                else:
                    keep.append(q)
                continue
            sent += 1
            done_pids.add(pid)
            box["log"].append({"page_id": pid, "title": q.get("title", ""), "at": clock.now_str(), "ok": True,
                               "error": ""})
        # 送っている間にほかのセッションが足した待ちを残す（読み直して、今回片づけたものだけ外す）
        latest = read_queue(db, fresh=True)
        tried = {str(q.get("page_id") or "") for q in keep}
        added_meanwhile = [q for q in latest["queue"]
                           if str(q.get("page_id") or "") not in done_pids | tried]
        box["queue"] = keep + added_meanwhile
        box["log"] = box["log"][-WRITEBACK_LOG_KEEP:]
        crud.set_setting(db, WRITEBACK_KEY, box)
        db.commit()
        return {"sent": sent, "left": len(box["queue"])}


def writeback_once() -> None:
    """待ちがあれば、送り直しの時刻になったものだけ送る（本体の DB）"""
    flush_writeback()


def writeback_loop() -> None:
    """LOOP_SEC ごとに送り直す（Notion の取り込みは1日1回なので、送り直しは取り込みと別に回す）"""
    loops.run_forever(LOOP_SEC, LOOP_SEC, writeback_once, name="Notion への書き戻し")
