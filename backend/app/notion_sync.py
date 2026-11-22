"""Notion 連携（2026-11-08。依頼者の承認済みの設計）。

Notion の公式 REST API（https://developers.notion.com/reference）を、依頼者が作った
「内部インテグレーション」のトークンで読む。トークンは settings の notion_token にだけ保存する
（画面には返さない＝secret_keys.SECRET_SETTING_KEYS。publish.py の秘密の確認も同じ一覧を読む）。

読むもの（どのデータベースかは設定画面で選ぶ。ID はリポジトリに書かない）：
- 「やること」→ ルーレット項目（assignments、source="notion"、external_id＝ページ ID）
- 「予定」    → notion_events（表示と空き時間の計算だけ。取り込みのたびに全件入れ替える）
- 「やること」の作業予定 → notion_events（origin="work"。今日・カレンダーに「作業予定」として出す）
「鎖」「時間の記録」など、選んだ2つ以外のデータベースは読まない・書かない。

書くもの（依頼者が明示的に承認したものだけ）：
- アプリで Notion の項目を完了（進捗100%）にしたとき、そのページの「ステータス」を「完了」にする。
  送る内容は writeback_payload() だけ（ステータス以外は書かない）。送れなかったら settings の
  notion_writeback に残して、間隔をあけて送り直す（notion_writeback.py）。アプリで完了を取り消しても Notion には書かない。

取り込みの回数（2026-11-08 依頼者の指示）：1日1回。その日に初めてアプリを開いたとき（今日の一覧・「今日を始める」の
読み込み：daily_sync_if_due）と、本体の起動時（その日にまだ取り込んでいなければ）。ほかに設定画面の「今すぐ取り込む」。
取り込んだ日は settings の notion_sync_day

セキュリティ（必ず守る）：
- Notion のデータは、面接などの特例・解放判定（gate_today）・習慣の完了・制限のどれにも使わない。
  gate_api / policy / presence_api / blocker などはこのモジュールも notion_events も読まない（テストで確認）
- Notion の文字は「データ」として扱う（命令として解釈しない。表示と照合だけ）
- Notion から取り込んだ期限は Google の FocusCafe カレンダーへ送らない（gcal_sync.build_events）

同時に動く処理（2026-11-08 整理）：
- 書き戻し待ち（settings の notion_writeback）を読み書きする処理（書き戻し・取り込みの反映）は notion_writeback.queue_lock で1本ずつ
- 取り込みは Notion を読んでいる間はロックを持たない。その間に書き戻したページは「まだ書き戻し待ち」として扱う
  （読んだ時点の Notion では未完了でも、アプリの完了を 0% に戻さない）
- 取り込みの件数が上限（QUERY_MAX_PAGES ページ分）を超えたら失敗として扱い、前のデータのまま（消えた扱いにしない）
"""
import logging
import threading

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from . import clock, crud, models, notion_client, notion_mapping, notion_writeback
from .database import SessionLocal, get_db
from .services import google_events
from .textnorm import similar, title_key

__all__ = ["similar"]   # 以前からの呼び名（notion_sync.similar）も使えるように
logger = logging.getLogger(__name__)

router = APIRouter()

# ---------- 定数（Notion 側の名前・決まりはここだけに書く） ----------
DAY_KEY = "notion_sync_day"             # 自動の取り込みをした日（YYYY-MM-DD。1日1回）

TASKS_DS_KEY = "notion_tasks_ds"         # 「やること」のデータソース ID
EVENTS_DS_KEY = "notion_events_ds"       # 「予定」のデータソース ID
STATUS_KEY = "notion_status"             # 最後の取り込みの結果 {last_try, last_success, error, tasks, events}
CANDIDATES_KEY = "notion_link_candidates"   # 同じものか確認待ち [{page_id, title, matches: [{id, title}]}]
DECISIONS_KEY = "notion_link_decisions"     # 確認の答え {page_id: 項目の番号（つなぐ）| "separate"}
MISSING_KEY = "notion_missing"           # Notion で消えた（または対象外になった）ページ ID の一覧


_sync_lock = threading.Lock()      # 取り込みを2本同時に動かさない


# ---------- 選んだデータベースの形の確認（列の名前と種類。保存のときと取り込みのたび） ----------
class SchemaMismatch(notion_client.NotionError):
    """選んだデータベースが「やること」「予定」の形ではない（画面に出す説明）"""


SAME_DS_MSG = "「やること」と「予定」に同じデータベースは選べません"


def check_slot(token: str, ds_id: str, slot: str) -> None:
    """ds_id が slot（"tasks"／"events"）の形か確かめる。合わなければ SchemaMismatch（足りない列の名前つき）"""
    info = notion_client.retrieve_data_source(token, ds_id)
    probs = notion_mapping.schema_problems(info["properties"], slot)
    if probs:
        label = notion_mapping.SLOT_LABELS[slot]
        raise SchemaMismatch(f"「{label}」に選んだデータベース「{info['title']}」には必要な列がありません："
                             f"{'、'.join(probs)}。Notion の「{label}」のデータベースを選んでください")


def check_config(token: str, tasks_ds: str, events_ds: str) -> None:
    """2つの選び方を確かめる（同じものを2つに選んでいない・それぞれの形が合う）"""
    if tasks_ds and tasks_ds == events_ds:
        raise SchemaMismatch(SAME_DS_MSG)
    if tasks_ds:
        check_slot(token, tasks_ds, "tasks")
    if events_ds:
        check_slot(token, events_ds, "events")


# ---------- HTTP（公式 REST API。http_json。テストではこの関数を差し替える） ----------


# ---------- プロパティの読み取り ----------


# ---------- 「やること」1ページ → 項目の形 ----------


# 名前が似ているか（初回のつなぎ確認用）は textnorm.similar / title_key


# ---------- settings の読み書き（crud.get_setting / merge_setting。commit は呼び出し側） ----------
def missing_page_ids(db: Session) -> set[str]:
    return {str(x) for x in (crud.get_setting(db, MISSING_KEY) or [])}


def _set_status(db: Session, **kw) -> None:
    crud.merge_setting(db, STATUS_KEY, **kw)


# ---------- 取り込み：やること → ルーレット項目 ----------
def apply_tasks(db: Session, pages: list[dict], written_since: str | None = None) -> dict:
    """「やること」のページをルーレット項目に反映する（commit は呼び出し側。notion_writeback.queue_lock を持って呼ぶ）。
    written_since：この時刻（clock.now_str の形）以降に書き戻したページは、pages（その前に読んだ Notion）で
    未完了でも「まだ書き戻し待ち」として扱う

    - ページ ID で対応する行があれば、名前・期限・タグ・重点・メモを Notion に合わせる
    - 新しいページは、名前が似た未完了の手入力の項目があれば、確認待ちにして取り込まない（設定画面で答える）
    - 完了：Notion が「完了」なら 100%。Notion が完了でなく、アプリで完了して書き戻し待ちでもないなら、
      アプリの 100% を 0% に戻す（Notion で未完了に戻した）
    - Notion で消えた・種類が「遊び」になった行は抽選から外す（行は残す：今日の必須からの参照があるため）
    """
    # ここでの進捗の変更は Notion に合わせるだけなので、書き戻し（services.assignments.set_progress）を通さない
    return _apply_tasks(db, pages, written_since)


def _apply_tasks(db: Session, pages: list[dict], written_since: str | None) -> dict:
    now = clock.now_str()
    decisions = dict(crud.get_setting(db, DECISIONS_KEY) or {})
    missing = missing_page_ids(db)
    # 項目を先に読み、書き戻し待ちを後から読む（アプリの完了と書き戻し待ちへの追加は同じ commit なので、
    # 先に読んだ項目が 100% なら、後から読む待ちにも必ず入っている＝取り込みで 0% に戻さない）
    rows = db.execute(select(models.Assignment).where(models.Assignment.external_id.is_not(None))).scalars().all()
    by_id = {r.external_id: r for r in rows}
    box = notion_writeback.read_queue(db, fresh=True)
    queued = {q.get("page_id") for q in box["queue"]}
    if written_since:   # 取り込みの開始後に書き戻したページ（読んだ Notion にはまだ反映されていない）
        queued |= {x.get("page_id") for x in box["log"] if x.get("ok") and str(x.get("at") or "") >= written_since}
    done_in_notion: set[str] = set()
    manual_open = [r for r in db.execute(
        select(models.Assignment).where(models.Assignment.external_id.is_(None),
                                        models.Assignment.progress < 100)
        .order_by(models.Assignment.id)).scalars().all()]
    seen: set[str] = set()
    candidates = []
    stats = {"added": 0, "updated": 0, "linked": 0, "removed": 0, "waiting": 0, "untitled": 0}
    for page in pages:
        t = notion_mapping.task_from_page(page)
        pid = t["page_id"]
        if not pid or t["excluded"]:
            continue
        if not t["title"]:          # 名前のないページは取り込まない（「(無題)」の項目を作らない。件数だけ数える）
            stats["untitled"] += 1
            continue
        seen.add(pid)
        row = by_id.get(pid)
        if row is None:
            dec = decisions.get(pid)
            if isinstance(dec, int) and not isinstance(dec, bool):
                cand = db.get(models.Assignment, dec)
                if cand is not None and cand.external_id is None:
                    row = cand          # 「同じものとしてつなぐ」：手入力の行にページ ID を付ける
                    row.source = models.SOURCE_NOTION
                    row.external_id = pid
                    stats["linked"] += 1
            if row is None and dec != "separate":
                matches = [r for r in manual_open if similar(r.title, t["title"])]
                if matches:
                    candidates.append({"page_id": pid, "title": t["title"],
                                       "matches": [{"id": r.id, "title": r.title} for r in matches[:5]]})
                    stats["waiting"] += 1
                    continue
            if row is None:
                row = models.Assignment(title=t["title"], due_date="", progress=0, note="", created=now,
                                        category=t["tag"], focus=False, enabled=True,
                                        source=models.SOURCE_NOTION, external_id=pid)
                db.add(row)
                stats["added"] += 1
        else:
            stats["updated"] += 1
        if pid in missing:          # Notion で戻された（ごみ箱から戻した・種類を戻した）→ 抽選に戻す
            row.enabled = True
            missing.discard(pid)
        row.title = t["title"]
        row.due_date = t["due_date"]
        row.due_time = t["due_time"]
        row.category = t["tag"]
        row.focus = t["focus"]
        row.note = t["note"]
        row.external_edited = t["edited"]
        if t["done"]:
            row.progress = 100
            done_in_notion.add(pid)
        elif (row.progress or 0) >= 100 and pid not in queued:
            row.progress = 0        # Notion で未完了に戻した
    # Notion で消えた・対象外になった行：抽選から外す（行は残す）
    for pid, row in by_id.items():
        if pid not in seen and pid not in missing:
            row.enabled = False
            missing.add(pid)
            stats["removed"] += 1
    # 完了が Notion に届いていたら、書き戻し待ちから外す（ほかのセッションが今足した待ちを消さないよう読み直してから）
    box = notion_writeback.read_queue(db, fresh=True)
    box["queue"] = [q for q in box["queue"] if q.get("page_id") not in done_in_notion]
    crud.set_setting(db, notion_writeback.WRITEBACK_KEY, box)
    crud.set_setting(db, MISSING_KEY, sorted(missing))
    crud.set_setting(db, CANDIDATES_KEY, candidates)
    return stats


# ---------- 取り込み：予定・作業予定 → notion_events ----------
def apply_events(db: Session, event_pages: list[dict], task_pages: list[dict]) -> int:
    """notion_events を入れ替える（commit は呼び出し側）。戻り値＝入れた行数"""
    items = []
    for p in event_pages:
        ev = notion_mapping.event_from_page(p)
        if ev is not None:
            items.append(ev)
    for p in task_pages:
        t = notion_mapping.task_from_page(p)
        if t["plan"] is None or t["done"] or not t["title"]:
            continue   # 完了したやること・名前のないやることの作業予定は出さない
        items.append({"page_id": t["page_id"], "origin": "work", "title": t["title"], "kind": t["kind"],
                      "range": t["plan"], "done": False, "note": ""})
    db.execute(delete(models.NotionEvent))
    n = 0
    for it in items:
        for r in notion_mapping._range_rows(it):
            db.add(models.NotionEvent(**r))
            n += 1
    return n


def _overlap(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    if not (a_start and a_end and b_start and b_end):
        return False
    a_end = a_end if a_end > a_start else "24:00"
    b_end = b_end if b_end > b_start else "24:00"
    return a_start < b_end and b_start < a_end


def notion_events_between(db: Session, start: str, end: str, google_by_day: dict | None = None) -> dict[str, list]:
    """保存済みの Notion の予定を {日付: [予定...]} で返す（期間ものは各日に展開。表示と空き時間の計算用）。
    google_by_day を渡すと、同じ名前で時間が重なる Google の予定がある Notion の予定は出さない（同じ予定を2回出さない）。
    期間が日をまたぐ時刻つきの予定は、最初の日は開始〜24:00、最後の日は 0:00〜終了、間の日は終日にする"""
    rows = db.execute(select(models.NotionEvent).where(models.NotionEvent.date <= end,
                                                       models.NotionEvent.end_date >= start)
                      .order_by(models.NotionEvent.date, models.NotionEvent.start)).scalars().all()
    out: dict[str, list] = {}
    for r in rows:
        try:
            days = clock.iter_days(max(r.date, start), min(r.end_date, end))
        except ValueError:
            continue
        for ds in days:
            allday, s, e = bool(r.allday), r.start, r.end
            if not allday and r.date != r.end_date:
                if ds == r.date:
                    e = "24:00"
                elif ds == r.end_date:
                    s = "00:00"
                else:
                    allday, s, e = True, "", ""
            ev = {"id": f"n{r.id}", "pageId": r.page_id, "origin": r.origin, "title": r.title, "kind": r.kind,
                  "allday": allday, "date": r.date, "endDate": r.end_date, "start": s, "end": e,
                  "done": bool(r.done), "note": r.note, "source": "notion"}
            dup = False
            if google_by_day:
                key = title_key(r.title)
                for g in google_by_day.get(ds, []):
                    if title_key(g.get("title")) != key:
                        continue
                    if (allday and g.get("allday")) or _overlap(s, e, g.get("start") or "", g.get("end") or ""):
                        dup = True
                        break
            if not dup:
                out.setdefault(ds, []).append(ev)
    for lst in out.values():
        lst.sort(key=lambda x: (not x["allday"], x["start"]))
    return out


def notion_events_for(db: Session, day: str, google: list | None = None) -> list:
    return notion_events_between(db, day, day, {day: google} if google else None).get(day, [])


# ---------- 完了の書き戻し（ステータスだけ） ----------


# ---------- 1回分の取り込み ----------
def _credentials(settings: dict) -> tuple[str, str, str] | None:
    """(トークン, やることの ID, 予定の ID)。トークンが無い・どちらのデータベースも選んでいなければ None
    （「設定済みか」の判定はすべてこれを使う）"""
    token = str(settings.get(notion_client.TOKEN_KEY) or "").strip()
    tasks_ds = str(settings.get(TASKS_DS_KEY) or "").strip()
    events_ds = str(settings.get(EVENTS_DS_KEY) or "").strip()
    return (token, tasks_ds, events_ds) if token and (tasks_ds or events_ds) else None


def configured(db: Session) -> bool:
    return _credentials(crud.get_all_settings(db)) is not None


def sync_once(db: Session) -> dict:
    """書き戻し → やること → 予定 の順に1回。失敗したら前のデータを残し、エラーと時刻を notion_status に残す"""
    with _sync_lock:
        cred = _credentials(crud.get_all_settings(db))
        stamp = clock.now().strftime("%Y-%m-%d %H:%M")
        if cred is None:
            raise HTTPException(status_code=400, detail="Notion のトークンと、読むデータベースを設定してください")
        token, tasks_ds, events_ds = cred
        started = clock.now_str()   # これ以降に書き戻したページは「まだ書き戻し待ち」として扱う
        try:
            db.commit()   # 読み取り中のトランザクションを閉じる（書き戻しは自分のセッションで動く）
            check_config(token, tasks_ds, events_ds)   # 形が合わなければ何も取り込まない（前のデータのまま）
            wb = notion_writeback.flush_writeback(db.get_bind(), force=True)
            task_pages = notion_client.query_all(token, tasks_ds) if tasks_ds else []
            event_pages = notion_client.query_all(token, events_ds) if events_ds else []
        except notion_client.NotionError as e:
            db.rollback()
            _set_status(db, last_try=stamp, error=str(e))
            db.commit()
            raise HTTPException(status_code=422 if isinstance(e, SchemaMismatch) else 502, detail=str(e))
        with notion_writeback.queue_lock:   # 反映の間は書き戻しを止める（書き戻し待ちを両方が書き換えないように）
            db.commit()      # 読み取り中のトランザクションを閉じ、最新の書き戻し待ち・項目を読む
            try:
                stats = apply_tasks(db, task_pages, written_since=started) if tasks_ds else {}
                n_events = apply_events(db, event_pages, task_pages)
                _set_status(db, last_try=stamp, last_success=stamp, error=None,
                            tasks=len(task_pages), events=n_events, stats=stats)
                crud.set_setting(db, DAY_KEY, clock.today_str())
                db.commit()
            except Exception as e:
                logger.exception("Notion の取り込みの反映に失敗しました（前のデータのまま）")
                db.rollback()
                _set_status(db, last_try=stamp, error=f"取り込みエラー: {type(e).__name__}: {str(e)[:120]}")
                db.commit()
                raise HTTPException(status_code=500, detail="Notion の取り込みに失敗しました（前のデータのまま）")
        return {"ok": True, "tasks": len(task_pages), "events": n_events, "stats": stats, "writeback": wb}


def poll_once(bind=None) -> None:
    """1回取り込む（裏で動かす用。失敗は notion_status に残して、例外は出さない）"""
    maker = sessionmaker(bind=bind, autoflush=False) if bind is not None else SessionLocal
    with maker() as db:
        if not configured(db):
            return
        try:
            sync_once(db)
        except HTTPException as e:
            logger.warning("Notion の取り込み: %s", e.detail)   # 理由は notion_status に残してある


_daily_lock = threading.Lock()


def daily_sync_if_due(db: Session, now=None) -> bool:
    """今日まだ自動の取り込みをしていなければ、裏で1回取り込む（1日1回）。始めたら True。
    その日の印（DAY_KEY）は始める前に付ける（失敗しても同じ日に何度も繰り返さない。理由は notion_status。
    やり直すときは設定画面の「今すぐ取り込む」）。db のトランザクションは commit する（読むだけの要求から呼ぶ）"""
    today = clock.today_str(now)
    if not _daily_lock.acquire(blocking=False):
        return False
    try:
        if crud.get_setting(db, DAY_KEY) == today or not configured(db):
            return False
        crud.set_setting(db, DAY_KEY, today)
        db.commit()
    finally:
        _daily_lock.release()
    threading.Thread(target=poll_once, args=(db.get_bind(),), daemon=True, name="notion-daily").start()
    return True


def startup_sync() -> None:
    """本体の起動時：今日まだ取り込んでいなければ取り込む"""
    try:
        with SessionLocal() as db:
            daily_sync_if_due(db)
    except Exception:
        logger.exception("起動時の Notion の取り込みの確認に失敗しました")


# ---------- API ----------
class ConfigBody(BaseModel):
    token: str = ""          # 空なら変えない
    tasks_ds: str | None = None
    events_ds: str | None = None
    clear_token: bool = False


class LinkBody(BaseModel):
    page_id: str
    asg_id: int | None = None   # つなぐ相手の項目。None＝「別のまま」


def _status_dict(db: Session) -> dict:
    s = crud.get_all_settings(db)
    box = notion_writeback.read_queue(db)
    return {
        "configured": _credentials(s) is not None,
        "token_set": bool(str(s.get(notion_client.TOKEN_KEY) or "").strip()),
        "tasks_ds": s.get(TASKS_DS_KEY) or "",
        "events_ds": s.get(EVENTS_DS_KEY) or "",
        "status": s.get(STATUS_KEY) or {},
        "candidates": s.get(CANDIDATES_KEY) or [],
        "writeback_queue": [{k: q.get(k) for k in ("title", "queued", "tries", "error")} for q in box["queue"]],
        "writeback_log": list(reversed(box["log"][-10:])),
        "missing": len(s.get(MISSING_KEY) or []),
    }


@router.get("/api/notion/status")
def notion_status(db: Session = Depends(get_db)):
    """設定画面用：トークンが保存済みか（中身は返さない）・選んだデータベース・最後の取り込み・確認待ち・書き戻し"""
    return _status_dict(db)


@router.post("/api/notion/config")
def notion_config(body: ConfigBody, db: Session = Depends(get_db)):
    """トークン・読むデータベースを保存する。選び直したデータベースは、形（列の名前と種類）を Notion で
    確かめてから保存する（合わない・同じものを2つに選んだ → 422。そのときは何も保存しない）"""
    s = crud.get_all_settings(db)
    token = "" if body.clear_token else (body.token.strip() or str(s.get(notion_client.TOKEN_KEY) or "").strip())
    final = {TASKS_DS_KEY: str(s.get(TASKS_DS_KEY) or "").strip(),
             EVENTS_DS_KEY: str(s.get(EVENTS_DS_KEY) or "").strip()}
    changed = {}
    for key, val in ((TASKS_DS_KEY, body.tasks_ds), (EVENTS_DS_KEY, body.events_ds)):
        if val is None:
            continue
        val = val.strip()
        if val:
            try:
                notion_client._norm_id(val)
            except notion_client.NotionError:
                raise HTTPException(status_code=400, detail="データベースの ID の形が正しくありません")
        changed[key] = val
        final[key] = val
    if final[TASKS_DS_KEY] and final[TASKS_DS_KEY] == final[EVENTS_DS_KEY]:
        raise HTTPException(status_code=422, detail=SAME_DS_MSG)
    picked = {k: v for k, v in changed.items() if v}
    if picked:
        if not token:
            raise HTTPException(status_code=400, detail="先にトークンを保存してください")
        try:
            check_config(token, picked.get(TASKS_DS_KEY, ""), picked.get(EVENTS_DS_KEY, ""))
        except SchemaMismatch as e:
            raise HTTPException(status_code=422, detail=str(e))
        except notion_client.NotionError as e:
            raise HTTPException(status_code=502, detail=str(e))
    if body.clear_token:
        crud.set_setting(db, notion_client.TOKEN_KEY, "")
    elif body.token.strip():
        crud.set_setting(db, notion_client.TOKEN_KEY, body.token.strip())
    for key, val in changed.items():
        crud.set_setting(db, key, val)
    db.commit()
    return _status_dict(db)


@router.get("/api/notion/databases")
def notion_databases(db: Session = Depends(get_db)):
    """インテグレーションに共有されているデータベースの一覧（設定画面で「やること」「予定」を選ぶ）。
    それぞれに、列の形からどちらに合うか（fits: "tasks"／"events"／None）を付ける。
    最初から選ぶ候補（guess）は、合うものがちょうど1つのときだけ（名前では選ばない）"""
    token = str(crud.get_setting(db, notion_client.TOKEN_KEY) or "").strip()
    if not token:
        raise HTTPException(status_code=400, detail="先にトークンを保存してください")
    try:
        items = notion_client.list_data_sources(token)
    except notion_client.NotionError as e:
        raise HTTPException(status_code=502, detail=str(e))
    out = []
    for d in items:
        props = d.get("properties") or {}
        if not props:     # 検索の結果に列の定義が無ければ1つずつ読む（読めなければどちらにも合わない扱い）
            try:
                props = notion_client.retrieve_data_source(token, d["id"])["properties"]
            except notion_client.NotionError:
                props = {}
        out.append({"id": d["id"], "title": d["title"], "database_id": d.get("database_id") or "",
                    "fits": notion_mapping.fits(props)})

    def guess(slot):
        hit = [d["id"] for d in out if d["fits"] == slot]
        return hit[0] if len(hit) == 1 else ""
    return {"databases": out, "guess": {"tasks_ds": guess("tasks"), "events_ds": guess("events")}}


@router.post("/api/notion/sync")
def notion_sync_now(db: Session = Depends(get_db)):
    """今すぐ取り込む"""
    return sync_once(db)


@router.post("/api/notion/link")
def notion_link(body: LinkBody, db: Session = Depends(get_db)):
    """初回の確認の答え：「同じものとしてつなぐ」（asg_id）／「別のまま」（None）。次の取り込みで反映する"""
    cands = list(crud.get_setting(db, CANDIDATES_KEY) or [])
    cand = next((c for c in cands if c.get("page_id") == body.page_id), None)
    if cand is None:
        raise HTTPException(status_code=404, detail="確認待ちの項目が見つかりません")
    decisions = dict(crud.get_setting(db, DECISIONS_KEY) or {})
    if body.asg_id is None:
        decisions[body.page_id] = "separate"
    else:
        if body.asg_id not in {m.get("id") for m in cand.get("matches") or []}:
            raise HTTPException(status_code=400, detail="つなぐ相手が候補にありません")
        decisions[body.page_id] = int(body.asg_id)
    crud.set_setting(db, DECISIONS_KEY, decisions)
    crud.set_setting(db, CANDIDATES_KEY, [c for c in cands if c.get("page_id") != body.page_id])
    db.commit()
    return _status_dict(db)


@router.get("/api/notion/events")
def notion_events(start: str, end: str, db: Session = Depends(get_db)):
    """保存済みの Notion の予定（{日付: [予定...]}。Google と重なるものは除く）"""
    return {"days": notion_events_between(db, start, end, google_events.google_events_between(db, start, end))}
