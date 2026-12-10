"""シート（Google スプレッドシート）との読み書き（2026-12-03 スプレッドシート連携 第2段階）。Apps Script を呼ぶのはここだけ。

読む（Apps Script の sheet_app_view を1回呼ぶと、やること全部・予定・スマホの保留・上限の分数・版がそろう）：
- 本体を起動したとき（ループの最初の回）・画面を開いた／待機中のタブから戻ったとき（POST /api/sheet/refresh。
  前回から REFRESH_MIN_GAP_SEC 秒以内なら読まずに写しを返す）・書いたあと・REFRESH_SEC ごと（PC が動いている間だけ）
- Google 連携がオフ・合言葉が合っていない間（gcal_sync.token_backoff_active）は読まない
書く（どれも PC の合言葉。スマホのホーム（Tailscale）からは書かない）：
- やった時間（task_add_minutes）：結び付き（sheet_task_time）の pending を TICK_SEC ごとに送る。送るのは数えた分
- 完了（task_complete）・保留の取り消し（task_pending_clear）・思考メモ（memo_add）：送信待ち（settings.sheet_outbox）に入れて
  すぐ返事をし、送るのは裏のループ（kick で待たずに起こす。2026-12-04：画面が Apps Script の往復（完了＋読み直しで10秒ほど）を
  待たないように）。断られた・名前が違う・見つからないは、今までどおり「答えが要るもの」で本人に聞く
- 書く依頼にはすべて req_id を付け、保存してから送る。Apps Script は同じ req_id を6時間覚えている（同じ依頼を2回実行しない）
  ので、自動のやり直しは最初に送ってから AUTO_RETRY_LIMIT_SEC（5時間）まで。過ぎたら送る前に止めて本人に聞く
  （足せたか分からない。PC を切って6時間あとに起動しても、同じ番号で2回目を送らない：点検 2）
- 問い（今日の分が終わった・締切の日）を足すのは update_asks だけ（裏のループ。写しの読み直し・答えと同じロックの中：点検 5）
- 上限の分数（sheet_cap_set）だけは、その場で送って結果を返す（制限中は 423：sheet_api）
起こりうることごとの動き（通信切れ・返事が消える・busy・上限・名前の違い・ID の重なり・古い Apps Script・0時またぎ）は
docs/HANDOFF.md の「スプレッドシート連携（第2段階）」の表
"""
import logging
import threading
import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, crud, gcal_sync, http_json, loops, models, widget_state
from .database import SessionLocal
from .services import sheet_cache, sheet_time

logger = logging.getLogger(__name__)

TICK_SEC = 30                  # 送信待ちを送る・写しが古ければ読む間隔
REFRESH_SEC = 300              # 写しを読み直す間隔（Google の予定の読み取りと同じ5分）
REFRESH_MIN_GAP_SEC = 30       # 画面からの読み直しは、前に読もうとしてからこれ以上あける
SHEET_TIMEOUT = 45             # 1回の呼び出しの待ち時間の上限（秒）
RETRY_STEPS_SEC = (60, 120, 300, 600, 1800)   # 通信が切れた・時間切れのときの、やり直しの間隔（1→2→5→10→30分）
BUSY_RETRY_SEC = 60            # busy（写しのトリガーがロックを持っている）・row moved（人の並べ替え）
QUOTA_RETRY_SEC = 1800         # Google の1日の上限に近い・合言葉の失敗の締め出し
DUP_RETRY_SEC = 900            # 同じ ID が2行（写しが次の回に番号を振り直すまで）
AUTO_RETRY_LIMIT_SEC = 5 * 3600   # 自動で送り直すのはここまで（Apps Script が req_id を覚えている6時間より短く）
MEMO_MAX = 2000                # 思考メモの長さ（Apps Script の SHEET_TEXT_LIMITS.memo と同じ）
REVIEW_MAX = 500               # 振り返りの長さ（Apps Script の SHEET_TEXT_LIMITS.note と同じ）
MINUTES_MAX = 10000            # 実際(分)の上限（Apps Script の SHEET_MINUTES_MAX と同じ）
CAP_RANGE = (10, 600)          # 1日あたりの必要時間の上限（Apps Script の SHEET_DAILY_CAP_MIN・MAX と同じ）

_NET = threading.RLock()       # Apps Script とのやり取りは1本ずつ（読む・送る。通信の間じゅう持つ）
_LOCK = threading.RLock()      # 写し・送信待ち・結び付きの状態の読み書き（短く持つ。通信の間は持たない：2026-12-04）
# 決まり：_NET を持ったまま _LOCK を取るのはよい。_LOCK を持ったまま _NET を待たない（行き詰まらないように）。
# 状態の読み書きは _LOCK の中で db.expire_all() してから（ほかのセッション＝画面の操作・裏のループが書いた値を読む）
_POSTING: dict[int, str] = {}  # いま送っている結び付きの行（番号 → やることの ID）。_LOCK の中で読み書きする
_WAKE = threading.Event()      # 送信待ちを足したときに裏のループを起こす（kick）


def kick() -> None:
    """送信待ちを足した：裏のループを TICK_SEC 待たずに起こす（送る・読み直すのは裏のループ。画面の操作は Apps Script を待たない）"""
    _WAKE.set()


def _sleep_or_wake(sec: float) -> None:
    """裏のループの待ち：sec 秒か、kick されるまで"""
    _WAKE.wait(sec)
    _WAKE.clear()


# ---------- 返事の見分け ----------
def classify(error: str) -> tuple[str, float | None]:
    """Apps Script の断りの文 → (種類, 次に試すまでの秒)。種類：
    retry（あとでやり直す）／mismatch（名前が違う）／not_found（シートに無い）／old_gas（口が無い）／token（合言葉）"""
    e = str(error or "")
    low = e.lower()
    if low.startswith("bad token"):
        return "token", None
    if low == "unknown action":
        return "old_gas", None
    if low == "name mismatch":
        return "mismatch", None
    if low == "task not found":
        return "not_found", None
    if low.startswith("busy") or low.startswith("row moved"):
        return "retry", BUSY_RETRY_SEC
    if low.startswith("duplicate id"):
        return "retry", DUP_RETRY_SEC
    if ("too many" in low or "service invoked" in low or "quota" in low or "上限" in e):
        return "retry", QUOTA_RETRY_SEC
    return "retry", None


def retry_after(tries: int, error: str) -> float:
    """tries 回目の失敗のあと、次に試すまでの秒"""
    kind, wait = classify(error)
    if wait is not None:
        return wait
    return RETRY_STEPS_SEC[max(0, min(int(tries or 1) - 1, len(RETRY_STEPS_SEC) - 1))]


# ---------- 状態 ----------
def _status(db: Session) -> dict:
    return dict(crud.get_setting(db, sheet_cache.STATUS_KEY) or {})


def _save_status(db: Session, st: dict) -> None:
    crud.set_setting(db, sheet_cache.STATUS_KEY, st)
    db.commit()


def _writable(db: Session) -> None:
    """書いてよいか（Google 連携がつながっていて、Apps Script が新しく、合言葉が PC 用）。だめなら 409（画面に出す文）"""
    settings = crud.get_all_settings(db)
    if gcal_sync.gas_target_if_configured(settings) is None:
        raise HTTPException(status_code=409, detail="Google 連携がオフか、Apps Script の URL と合言葉が入っていません")
    st = settings.get(sheet_cache.STATUS_KEY) or {}
    if st.get("state") in ("old_gas", "token", "not_set"):
        raise HTTPException(status_code=409, detail=str(st.get("error") or "シートに書けません"))


# ---------- 読む ----------
def refresh(db: Session, *, force: bool = False, after_write: bool = False, now_ts: float | None = None) -> dict:
    """写しを読み直す。force：画面から（REFRESH_MIN_GAP_SEC 以内なら読まない）。after_write：書いたあと（すぐ読む）。
    どちらでもなければ、次に読む時刻（status.next_ts）になっていなければ読まない。いまの状態を返す。
    読んでいる間（通信）は _LOCK を持たない（完了などを送信待ちに積む操作を待たせない）"""
    with _NET:
        with _LOCK:
            db.expire_all()
            now = clock.timestamp() if now_ts is None else now_ts
            settings = crud.get_all_settings(db)
            st = dict(settings.get(sheet_cache.STATUS_KEY) or {})
            target = gcal_sync.gas_target_if_configured(settings)
            if target is None or gcal_sync.token_backoff_active(settings):
                return st
            if not after_write:
                if force and now - float(st.get("last_try_ts") or 0) < REFRESH_MIN_GAP_SEC:
                    return st
                if not force and now < float(st.get("next_ts") or 0):
                    return st
            url, token = target
            st["last_try_ts"] = now
            _save_status(db, st)   # 読み始めた時刻（画面からの読み直しが重なっても続けて読まない）
        try:
            r = gcal_sync.call_gas_reply(db, url, {"token": token, "action": "sheet_app_view"}, timeout=SHEET_TIMEOUT)
        except http_json.HttpError as e:
            with _LOCK:
                fails = int(st.get("fails") or 0) + 1
                st.update(state="error", error=f"シートを読めません（通信）：{str(e)[:120]}", fails=fails,
                          next_ts=now + RETRY_STEPS_SEC[min(fails - 1, len(RETRY_STEPS_SEC) - 1)])
                db.expire_all()
                _save_status(db, st)
                return st
        with _LOCK:
            db.expire_all()
            if r.get("ok"):
                _apply_view(db, r, now)
                st.update(state="ok", error=None, fails=0, next_ts=now + REFRESH_SEC, last_ok_ts=now,
                          gas_version=str(r.get("version") or "")[:40])
                _save_status(db, st)
                return st
            err = str(r.get("error") or "")
            kind, wait = classify(err)
            if kind == "token":
                st.update(state="token", error=gcal_sync.TOKEN_MISMATCH_TEXT, next_ts=now + QUOTA_RETRY_SEC)
            elif kind == "old_gas":
                st.update(state="old_gas", next_ts=now + REFRESH_SEC,
                          error=gcal_sync.unknown_action_text(crud.get_all_settings(db), "sheet_app_view",
                                                              gcal_sync.SHEET_MIN_GAS_VERSION))
            elif r.get("code") == "not_set":
                st.update(state="not_set", error="シートとまだつながっていません（Apps Script に SHEET_ID が入っていません）",
                          next_ts=now + REFRESH_SEC)
            else:
                text = ("Google の1日の上限に近いので、30分後に読み直します" if wait == QUOTA_RETRY_SEC
                        else f"シートを読めません：{err[:160]}")
                st.update(state="error", error=text, next_ts=now + (wait or REFRESH_SEC))
            if r.get("version"):
                st["gas_version"] = str(r.get("version"))[:40]
            _save_status(db, st)
            return st


def _apply_view(db: Session, r: dict, now: float) -> None:
    """読めた返事を写しに置き、その日の写しを合わせる（合言葉は返事に入っていないが、念のため除く）"""
    view = {k: v for k, v in r.items() if k not in ("ok", "token")}
    sheet_cache.save_cache(view, now, clock.now().strftime("%Y-%m-%d %H:%M"))
    old = crud.get_setting(db, sheet_cache.DAY_KEY)
    crud.set_setting(db, sheet_cache.DAY_KEY, sheet_cache.merge_day(old, view, now))
    asks = [a for a in crud.get_setting(db, sheet_cache.ASKS_KEY) or [] if a.get("date") == clock.today_str()]
    crud.set_setting(db, sheet_cache.ASKS_KEY, asks)


# ---------- 送る ----------
def _post(db: Session, payload: dict) -> tuple[str, dict | None, str]:
    """1件送る → (結果, 返事, エラーの文)。結果：ok／net（届いたか分からない）／その他は classify の種類"""
    target = gcal_sync.gas_target_if_configured(crud.get_all_settings(db))
    if target is None:
        return "off", None, "Google 連携がオフです"
    url, token = target
    try:
        r = gcal_sync.call_gas_reply(db, url, {"token": token, **payload}, timeout=SHEET_TIMEOUT)
    except http_json.HttpError as e:
        return "net", None, f"通信：{str(e)[:120]}"
    if r.get("ok"):
        return "ok", r, ""
    err = str(r.get("error") or "")
    return classify(err)[0], r, err[:200]


def _due(tries: int, last_try, error: str, now: float) -> bool:
    if not tries or last_try is None:
        return True
    return now >= float(last_try) + retry_after(tries, error)


NEED_ANSWER_STATES = ("unknown", "mismatch", "failed")   # 送信待ちのうち本人の答えが要るもの（resolve が受け付ける）
NET_PREFIX = "通信："           # _post の「届いたか分からない」の文の頭


def _expired(tries, first_ts, now: float) -> bool:
    """1回以上送っていて、最初に送ってから AUTO_RETRY_LIMIT_SEC を過ぎた（Apps Script が番号を忘れているかもしれない）"""
    return bool(tries) and now - float(first_ts or now) >= AUTO_RETRY_LIMIT_SEC


def _give_up_state(error: str) -> str:
    """送り直しをやめるときの状態：前の失敗が通信（届いたか分からない）なら unknown、断られていた（足せていない）なら failed"""
    return "unknown" if str(error or "").startswith(NET_PREFIX) else "failed"


def _send_time_rows(db: Session, now_ts: float | None = None, only_task: str = "", force: bool = False,
                    only_in_flight: bool = False) -> tuple[str, bool]:
    """結び付きの pending を送る → ("stop" か "", 何か足せたか)。合言葉が合わない・連携がオフなら途中で止めて "stop"。
    足せたら呼び出し側が読み直す（写しのやった時間を新しくする。完了の実際(分)の初期値が古い値にならないように）。
    force：やり直しの間隔を待たない（完了の前）。only_in_flight：1回以上送ったものだけ。
    created_ts は最初に送った時刻（送る前に作った行は、最初に送るときに今の時刻にする）。
    呼ぶ側が _NET を持つ。送っている行は _POSTING に入れる（完了が merged にしない：complete）。
    今の時刻（5時間の判定・last_try）は行ごとに _LOCK の中で取る（前の行の通信が長くても古い時刻を使わない）。now_ts はテスト用"""
    wrote = False
    with _LOCK:
        db.expire_all()
        q = select(models.SheetTaskTime.id).where(models.SheetTaskTime.state == "pending")
        if only_task:
            q = q.where(models.SheetTaskTime.task_id == only_task)
        if only_in_flight:
            q = q.where(sheet_time.in_flight())
        ids = list(db.execute(q.order_by(models.SheetTaskTime.id)).scalars().all())
    for rid in ids:
        with _LOCK:
            db.expire_all()
            now = clock.timestamp() if now_ts is None else now_ts
            row = db.get(models.SheetTaskTime, rid)
            if row is None or row.state != "pending" or (only_in_flight and not row.tries):
                continue   # 待つ間に完了に含めた（merged）・答えた行
            if _expired(row.tries, row.created_ts, now):
                # 送る前に止める：同じ番号でも Apps Script が忘れていれば2回足される（点検 2）
                row.state = _give_up_state(row.error)
                db.commit()
                continue
            if not force and not _due(row.tries, row.last_try, row.error, now):
                continue
            payload = {"action": "task_add_minutes", "id": row.task_id, "minutes": int(row.credited), "req_id": row.req_id}
            if row.task_name:
                payload["expect_name"] = row.task_name
            _POSTING[rid] = row.task_id
        try:
            kind, r, err = _post(db, payload)
            with _LOCK:
                db.expire_all()
                row = db.get(models.SheetTaskTime, rid)
                if row is None:
                    continue
                if kind in ("token", "off", "old_gas"):
                    row.error = err          # 届いていない・実行されていない：送った回数に数えない
                    db.commit()
                    return "stop", wrote
                if not row.tries:
                    row.created_ts = now     # 最初に送った時刻（5時間はここから）
                row.tries = int(row.tries or 0) + 1
                row.last_try = now
                if kind == "ok":
                    row.state, row.error, row.sent_at = "sent", "", clock.now_str()
                    wrote = True
                elif kind == "mismatch":
                    row.state = "mismatch"
                    row.error = f"名前が「{row.task_name}」から「{str((r or {}).get('name') or '')[:80]}」に変わっています"
                elif kind == "not_found":
                    row.state, row.error = "not_found", "シートに無い（完了のタブへ移った・消された）ので、アプリにだけ残しました"
                else:
                    row.error = err
                    if _expired(row.tries, row.created_ts, now):
                        # 5時間たっても送れない：通信の失敗なら届いたか分からない。断られ続けたなら足せていない
                        row.state = _give_up_state(err)
                db.commit()
        finally:
            with _LOCK:
                _POSTING.pop(rid, None)
    return "", wrote


def _outbox(db: Session) -> list[dict]:
    return [dict(o) for o in crud.get_setting(db, sheet_cache.OUTBOX_KEY) or []]


def _save_outbox(db: Session, items: list[dict]) -> None:
    crud.set_setting(db, sheet_cache.OUTBOX_KEY, items)
    db.commit()


def _time_still_sending(db: Session, tid: str) -> bool:
    """そのやることの時間に、送る途中（1回以上送った pending）か、いま送っている行があるか（_LOCK の中で呼ぶ）。
    あれば完了はまだ送らない（完了は送る途中の時間を先に送ってから：点検 3）"""
    return sheet_time.in_flight_minutes(db, tid) > 0 or tid in _POSTING.values()


def _send_outbox(db: Session, now_ts: float | None = None, only_req: str = "") -> tuple[str, bool]:
    """送信待ち（完了・保留の取り消し・思考メモ）を送る → ("stop" か "", 何か送れたか)。呼ぶ側が _NET を持つ。
    送っている間（通信）は _LOCK を持たない。前後で送信待ちを読み直す（送っている間に足された分を消さない）。
    今の時刻は項目ごとに _LOCK の中で取る（now_ts はテスト用）"""
    wrote = False
    with _LOCK:
        db.expire_all()
        reqs = [o.get("req_id") for o in _outbox(db)
                if o.get("state") == "pending" and (not only_req or o.get("req_id") == only_req)]
    for req in reqs:
        with _LOCK:
            db.expire_all()
            now = clock.timestamp() if now_ts is None else now_ts
            items = _outbox(db)
            cur = next((o for o in items if o.get("req_id") == req), None)
            if cur is None or cur.get("state") != "pending":
                continue
            if _expired(cur.get("tries"), cur.get("first_ts") or cur.get("created_ts"), now):
                # 送る前に止める（思考メモが2つ・完了が2回にならないように：点検 2）
                cur["state"] = _give_up_state(cur.get("error"))
                _save_outbox(db, items)
                continue
            if not _due(cur.get("tries") or 0, cur.get("last_try"), cur.get("error") or "", now):
                continue
            if cur.get("action") == "task_complete" and _time_still_sending(db, str(cur.get("id") or "")):
                continue   # 送る途中の時間が先（送れた・答えが要るものになったあとで送る）
            action = cur["action"]
            payload = {**cur.get("payload", {}), "action": action, "req_id": req}
        kind, r, err = _post(db, payload)
        with _LOCK:
            db.expire_all()
            items = _outbox(db)   # 送っている間に足された分を消さないよう、読み直してから直す
            cur = next((o for o in items if o.get("req_id") == req), None)
            if cur is None:
                continue
            if kind in ("token", "off", "old_gas"):
                cur["error"] = err   # 届いていない・実行されていない：送った回数に数えない
                _save_outbox(db, items)
                return "stop", wrote
            if not cur.get("tries"):
                cur["first_ts"] = now   # 最初に送った時刻（5時間はここから）
            cur["tries"] = int(cur.get("tries") or 0) + 1
            cur["last_try"] = now
            done = kind == "ok" or (kind == "not_found" and action in ("task_complete", "task_pending_clear"))
            if done:
                items.remove(cur)   # 完了で not_found：もうシートの「やること」に無い（人が完了のタブへ移した）＝済み
                wrote = True
            elif kind == "mismatch":
                cur.update(state="mismatch", error="name mismatch", now_name=str((r or {}).get("name") or "")[:80])
            else:
                cur["error"] = err
                if _expired(cur.get("tries"), cur.get("first_ts"), now):
                    cur["state"] = _give_up_state(err)
            _save_outbox(db, items)
    return "", wrote


def flush(db: Session, *, now_ts: float | None = None, only_task: str = "", only_req: str = "") -> bool:
    """送信待ちと時間を送る（間隔のきたものだけ）。何か書けたら True（呼び出し側が読み直す）"""
    with _NET:
        with _LOCK:
            db.expire_all()
            settings = crud.get_all_settings(db)
        if gcal_sync.gas_target_if_configured(settings) is None or gcal_sync.token_backoff_active(settings):
            return False
        if (settings.get(sheet_cache.STATUS_KEY) or {}).get("state") == "token":
            return False
        wrote_time = False
        if not only_req:
            stop, wrote_time = _send_time_rows(db, now_ts, only_task)
            if stop == "stop":
                return wrote_time
        _stop, wrote = _send_outbox(db, now_ts, only_req)
        return wrote or wrote_time


def update_asks(db: Session) -> list[dict]:
    """問いを足す（今日の記録が結び付いたやることの、今日の分が終わった・締切の日）。問いを書くのはここだけ（点検 5）"""
    with _LOCK:
        db.expire_all()
        added = sheet_time.note_asks(db, sheet_time.linked_today(db))
        db.commit()
        return added


def step(db: Session) -> None:
    """裏のループの1回分：送信待ちがあれば送る・写しが古ければ読む・問いを足す"""
    wrote = flush(db)
    refresh(db, after_write=wrote)
    update_asks(db)


def tick() -> None:
    """裏のループ（TICK_SEC ごと）"""
    with SessionLocal() as db:
        step(db)


def loop() -> None:
    """本体の起動の20秒後から TICK_SEC ごと（最初の回で読む＝起動したとき）"""
    loops.run_forever(20, TICK_SEC, tick, name="シートの連携", sleep=_sleep_or_wake)


# ---------- 画面からの操作（sheet_api が呼ぶ） ----------
def _day(db: Session) -> dict:
    return dict(crud.get_setting(db, sheet_cache.DAY_KEY) or {})


def _name_of(db: Session, tid: str) -> str:
    entry = (_day(db).get("tier1") or {}).get(tid) or {}
    return str(sheet_cache.task_index(sheet_cache.load_cache()).get(tid, {}).get("name") or entry.get("name") or "")


def measuring_ids(db: Session) -> set[str]:
    """いま計測しているシートのやることの ID（小窓・集中モード。結び付く ID か、今日やる分の名前の一致）"""
    names: list[tuple[str, str]] = []   # (ID, 名前)
    w = widget_state.widget
    now = clock.timestamp()
    if w.measuring(now) and not w.stopping(now) and not w.auto_id:
        names.append((widget_state.peek_sheet_pick(w.task), str(w.task or "")))
    st = crud.focus_view(db)
    cur = st.get("current_task") or {}
    if st.get("page") == "active" and cur and st.get("start_time"):
        names.append((str(cur.get("sheet_task_id") or ""), str(cur.get("タスク") or "")))
    out = set()
    for tid, name in names:
        hit = sheet_time.resolve(db, name, tid)
        if hit:
            out.add(hit[0])
    return out


def _send_in_flight(db: Session, tid: str, *, all_pending: bool = False) -> None:
    """完了の前に、送る途中の時間を同じ req_id で先に送る（Apps Script が覚えていれば duplicate で二重にならない）。
    all_pending：一度も送っていない分も送る（実際(分)をシートのやった時間にするとき）。足せたら読み直す。
    _LOCK を持ったまま呼ばない（_NET を待つため）"""
    with _NET:
        _stop, wrote = _send_time_rows(db, None, only_task=tid, force=True, only_in_flight=not all_pending)
        if wrote:
            refresh(db, after_write=True)


def complete_preview(db: Session, task_id: str) -> dict:
    """完了のシートの初期値：実際(分)＝シートのやった時間＋一度も送っていない数えた分（＋読んだ後に送れた分）。
    送る途中（1回以上送った）の分は先に送ってから数える。足せたか分からない分（unknown）は入れずに数だけ返す"""
    tid = sheet_time.clean_id(task_id)
    if tid and sheet_time.in_flight_minutes(db, tid) > 0:
        _send_in_flight(db, tid)
    with _LOCK:
        db.expire_all()
        cache = sheet_cache.load_cache()
        t = sheet_cache.task_index(cache).get(tid) or {}
        # 写しを読んだ後に送った分は、写しのやった時間にまだ入っていない（次に読むまで）ので、送っていない分と一緒に足す
        unsent = sheet_time.unsent_minutes(db, tid, (cache or {}).get("fetched_ts") if cache else None)
        hist = sheet_time.history(db, tid)
        return {"id": tid, "name": t.get("name") or _name_of(db, tid), "done_min": int(t.get("done_min") or 0),
                "unsent_min": unsent, "minutes": int(t.get("done_min") or 0) + unsent,
                "in_flight_min": sheet_time.in_flight_minutes(db, tid),
                "unknown_min": sheet_time.unknown_minutes(db, tid),
                "measuring": tid in measuring_ids(db),
                "app_measured": hist["measured"], "app_credited": hist["credited"], "estimate": t.get("estimate")}


def _complete_gate(db: Session, tid: str) -> dict | None:
    """完了の前の確かめ（_LOCK の中）：二度押しなら already の返事、断られた完了が残っている・計測中なら 409"""
    items = _outbox(db)
    if any(o.get("action") == "task_complete" and o.get("id") == tid and o.get("state") == "pending" for o in items):
        return {"ok": True, "already": True, "sent": False}
    if any(o.get("action") == "task_complete" and o.get("id") == tid and o.get("state") in ("mismatch", "failed")
           for o in items):
        raise HTTPException(status_code=409, detail="前に押した完了がシートに断られています。"
                                                    "その他 › やること の「答えが要るもの」で答えてください")
    if tid in measuring_ids(db):
        raise HTTPException(status_code=409, detail="計測中のやることです。タイマーを止めてから完了にしてください")
    return None


def complete(db: Session, task_id: str, minutes: int | None, review: str = "") -> dict:
    """完了（2026-12-03 点検 3・4）：
    - 計測中のやることは 409（止めてから。止めた分を含めるため）
    - 送る途中（1回以上送った）の時間は、完了の前に同じ req_id で先に送る。それでも送れなければ 409（二重・欠けを避ける）
    - minutes あり：一度も送っていない時間だけ実際(分)に含めたことにする（merged。いま裏で送っている行は含めない）
    - minutes なし（初期値が読めなかった）：一度も送っていない時間も先に送り、実際(分)はシートのやった時間（merged にしない）
    - 足せたか分からない時間（unknown）は含めず、「答えが要るもの」に残す
    同じやることの完了がもう送信待ちにある・今日もう完了にした → already（二度押し：起こりうること 17）
    返事は送信待ちに入れたところで返す（queued。送るのは裏のループ：kick）。Apps Script を待つのは、送る途中の時間が
    あるとき・実際(分)が空のときだけ（先に送らないと決められないため）。状態のロック（_LOCK）は通信の外で短く持つ。
    送信待ちの完了は、そのやることに送る途中の時間がある間は送らない（_send_outbox）"""
    tid = sheet_time.clean_id(task_id)
    if not tid:
        raise HTTPException(status_code=422, detail="やることの ID の形が違います")
    if minutes is not None and not (0 <= int(minutes) <= MINUTES_MAX):
        raise HTTPException(status_code=422, detail=f"実際(分)は 0〜{MINUTES_MAX} にしてください")
    _writable(db)
    with _LOCK:
        db.expire_all()
        same = _complete_gate(db, tid)
        if same is not None:
            return same
        flying = sheet_time.in_flight_minutes(db, tid)
    if flying > 0 or minutes is None:
        _send_in_flight(db, tid, all_pending=minutes is None)
    with _LOCK:
        db.expire_all()
        same = _complete_gate(db, tid)   # 送っている間に、ほかの画面から押された・計測が始まった
        if same is not None:
            return same
        posting = {rid for rid, t in _POSTING.items() if t == tid}
        waiting = sheet_time.in_flight_minutes(db, tid)
        if minutes is None:
            waiting += sheet_time.unsent_minutes(db, tid) + sum(
                int(r.credited or 0) for r in (db.get(models.SheetTaskTime, rid) for rid in posting) if r is not None)
        if waiting > 0:
            raise HTTPException(status_code=409, detail=f"シートへ送る途中の時間（{waiting}分）があります。"
                                                        "つながってから、もう一度完了にしてください")
        if flying > 0 and minutes is not None:
            # 送る途中だった分を今送った：本人の実際(分)はその分を含めずに決めたので、開き直して確かめてもらう
            raise HTTPException(status_code=409, detail=f"送る途中だった時間（{flying}分）をシートに送りました。"
                                                        "開き直して実際(分)を確かめてください")
        day = _day(db)
        items = _outbox(db)
        name = _name_of(db, tid)
        if minutes is not None:
            for row in db.execute(select(models.SheetTaskTime).where(
                    models.SheetTaskTime.task_id == tid, sheet_time.never_sent())).scalars():
                if row.id not in posting:
                    row.state, row.error = "merged", "完了の実際(分)に含めました"
        payload = {"id": tid}
        if minutes is not None:
            payload["minutes"] = int(minutes)
        if review.strip():
            payload["review"] = review.strip()[:REVIEW_MAX]
        if name:
            payload["expect_name"] = name
        req = uuid.uuid4().hex
        items.append({"req_id": req, "action": "task_complete", "id": tid, "name": name, "label": name,
                      "payload": payload, "created_ts": clock.timestamp(), "tries": 0, "last_try": None,
                      "state": "pending", "error": ""})
        if day.get("date"):
            day["done_today"] = list(dict.fromkeys(list(day.get("done_today") or []) + [tid]))
            crud.set_setting(db, sheet_cache.DAY_KEY, day)
        asks = [a for a in crud.get_setting(db, sheet_cache.ASKS_KEY) or [] if a.get("id") != tid]
        crud.set_setting(db, sheet_cache.ASKS_KEY, asks)
        _save_outbox(db, items)   # 送る前に保存する（送っている途中で本体が止まっても、再起動のあとに同じ req_id で送る）
    kick()   # 送る・読み直すのは裏のループ（ここでは Apps Script を待たない）
    return {"ok": True, "sent": False, "queued": True, "state": "pending", "error": ""}


def _enqueue(db: Session, action: str, tid: str, name: str, payload: dict) -> dict:
    with _LOCK:
        db.expire_all()
        req = uuid.uuid4().hex
        items = _outbox(db)
        items.append({"req_id": req, "action": action, "id": tid, "name": name, "label": name, "payload": payload,
                      "created_ts": clock.timestamp(), "tries": 0, "last_try": None, "state": "pending", "error": ""})
        _save_outbox(db, items)
    kick()   # 送るのは裏のループ（ここでは Apps Script を待たない）
    return {"ok": True, "sent": False, "queued": True, "error": ""}


def pending_clear(db: Session, task_id: str) -> dict:
    """スマホで完了にした保留を「まだ終わっていない」にする"""
    tid = sheet_time.clean_id(task_id)
    if not tid:
        raise HTTPException(status_code=422, detail="やることの ID の形が違います")
    _writable(db)
    return _enqueue(db, "task_pending_clear", tid, _name_of(db, tid), {"id": tid})


def memo_add(db: Session, text: str) -> dict:
    """思考メモを足す（送信待ちを通す。送れなくても書いた文は消さない）"""
    body = str(text or "").strip()
    if not body:
        raise HTTPException(status_code=422, detail="メモが空です")
    if len(body) > MEMO_MAX:
        raise HTTPException(status_code=422, detail=f"メモは {MEMO_MAX} 文字までです")
    _writable(db)
    return _enqueue(db, "memo_add", "", body[:30], {"text": body})


def cap_set(db: Session, minutes: int) -> dict:
    """1日あたりの必要時間の上限を変える（その場で送る。制限中かは sheet_api が先に確かめる）"""
    if not (CAP_RANGE[0] <= int(minutes) <= CAP_RANGE[1]):
        raise HTTPException(status_code=422, detail=f"上限は {CAP_RANGE[0]}〜{CAP_RANGE[1]} 分にしてください")
    _writable(db)
    with _NET:
        kind, r, err = _post(db, {"action": "sheet_cap_set", "minutes": int(minutes), "req_id": uuid.uuid4().hex})
        if kind != "ok":
            raise HTTPException(status_code=502, detail=f"シートに書けませんでした：{err or kind}")
        refresh(db, after_write=True)
        return {"ok": True, "cap_min": (r or {}).get("cap_min")}


def answer_ask(db: Session, task_id: str, answer: str) -> dict:
    """今日の分の問いへの答え。all_done → 画面が完了のシートを開く（open_complete）／not_yet → 今日はもう聞かない"""
    tid = sheet_time.clean_id(task_id)
    if answer not in ("all_done", "not_yet"):
        raise HTTPException(status_code=422, detail="answer は all_done か not_yet です")
    with _LOCK:   # 写しの読み直し・問いを足すのと重ならない（点検 5）
        db.expire_all()
        asks = [a for a in crud.get_setting(db, sheet_cache.ASKS_KEY) or [] if a.get("id") != tid]
        crud.set_setting(db, sheet_cache.ASKS_KEY, asks)
        day = _day(db)
        if day.get("date"):
            day["asked"] = list(dict.fromkeys(list(day.get("asked") or []) + [tid]))
            crud.set_setting(db, sheet_cache.DAY_KEY, day)
        db.commit()
    return {"ok": True, "open_complete": tid if answer == "all_done" else ""}


def resolve(db: Session, kind: str, key: str, answer: str) -> dict:
    """本人の答えが要るもの（足せたか分からない・名前が違う・断られた）への答え。
    kind=time（結び付きの行。key は行の番号）：answer＝added（足せていた）／resend（足せていない・この名前で足す）／
    drop（送らない）。kind=outbox（key は req_id）：answer＝resend（もう一度送る。名前が違うときは名前を確かめずに）／drop"""
    with _LOCK:
        db.expire_all()
        if kind == "time":
            row = db.get(models.SheetTaskTime, int(key)) if str(key).isdigit() else None
            if row is None or row.state not in ("unknown", "mismatch", "failed", "not_found"):
                raise HTTPException(status_code=404, detail="その時間は見つかりません")
            if answer == "added":
                row.state, row.error, row.sent_at = "sent", "本人が「足せていた」と答えました", clock.now_str()
            elif answer == "resend":
                if row.state == "mismatch":
                    row.task_name = ""   # 名前を確かめずに足す（本人が「このやることに足す」と決めた）
                row.state, row.error, row.tries, row.last_try = "pending", "", 0, None
                row.req_id, row.created_ts = uuid.uuid4().hex, clock.timestamp()
            elif answer == "drop":
                row.state, row.error = "local", "本人が「送らない」と決めました"
            else:
                raise HTTPException(status_code=422, detail="answer は added・resend・drop です")
            db.commit()
            return {"ok": True}
        if kind == "outbox":
            items = _outbox(db)
            cur = next((o for o in items if o.get("req_id") == key), None)
            if cur is None:
                raise HTTPException(status_code=404, detail="その送信待ちは見つかりません")
            if cur.get("state") not in NEED_ANSWER_STATES:
                # 送っている最中・送る順番を待っているもの（pending）には答えられない（送った結果を上書きしない）
                raise HTTPException(status_code=409, detail="まだシートへ送っている途中です。送り終えてから答えてください")
            if answer == "resend":
                if cur.get("state") == "mismatch":
                    cur["payload"] = {k: v for k, v in (cur.get("payload") or {}).items() if k != "expect_name"}
                cur.update(state="pending", error="", tries=0, last_try=None, created_ts=clock.timestamp(),
                           req_id=uuid.uuid4().hex)
            elif answer == "drop":
                items.remove(cur)
                if cur.get("action") == "task_complete":   # 完了を取りやめた：今日やる分に戻し、含めた時間も送り直す
                    day = _day(db)
                    day["done_today"] = [x for x in day.get("done_today") or [] if x != cur.get("id")]
                    crud.set_setting(db, sheet_cache.DAY_KEY, day)
                    for row in db.execute(select(models.SheetTaskTime).where(
                            models.SheetTaskTime.task_id == cur.get("id"),
                            models.SheetTaskTime.state == "merged")).scalars():
                        row.state, row.error, row.tries, row.last_try = "pending", "", 0, None
                        row.req_id, row.created_ts = uuid.uuid4().hex, clock.timestamp()
            else:
                raise HTTPException(status_code=422, detail="answer は resend・drop です")
            _save_outbox(db, items)
            return {"ok": True}
        raise HTTPException(status_code=422, detail="kind は time か outbox です")
