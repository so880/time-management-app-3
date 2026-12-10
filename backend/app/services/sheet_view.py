"""シートの写しから、画面に出す形を作る（読むだけ。Apps Script は呼ばない。2026-12-03 第2段階）。

- view：GET /api/sheet/view の中身（状態・今日やる分・ほかの段・スマホの保留・問い・送信待ち）
- hide_duplicates：シートから写した Google の予定を、代わりに出すシートの行が写しにあるときだけ隠す
- sheet_items_between：カレンダー・今日の一覧に出すシートの予定（予定タブ）と締切（やること）

シートのやることは並べて出すだけで、制限の判定（解放の条件・必須）には使わない（第5段階で決める）。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock, crud, models
from . import google_events, sheet_cache, sheet_time

STALE_MIN = 10   # 最後に読めてからこれより古ければ「○分前の内容」と出す
COMPLETE_REFUSED = ("mismatch", "failed")   # 完了の送信待ちのうち、本人の答えが要るもの（行を「済み」に見せない）

STATE_TEXT = {
    "off": "Google 連携がオフか、Apps Script の URL と合言葉が入っていません",
    "not_set": "シートとまだつながっていません（Apps Script に SHEET_ID が入っていません）",
    "loading": "シートを読み込んでいます",
}


def _min_ago(now_ts: float, ts) -> int | None:
    try:
        return max(0, int((now_ts - float(ts)) // 60))
    except (TypeError, ValueError):
        return None


def status_of(settings: dict, cache: dict | None, now_ts: float) -> dict:
    """シートの部分の状態 {state, message, can_write, age_min}。
    state：ok／stale（○分前の内容）／error（文）／not_set／old_gas／token／off／loading"""
    from_gcal = bool(settings.get("gcal_enabled")) and bool((settings.get("gas_url") or "").strip()) \
        and bool((settings.get("gas_token") or "").strip())
    st = settings.get(sheet_cache.STATUS_KEY) or {}
    age = _min_ago(now_ts, (cache or {}).get("fetched_ts"))
    if not from_gcal:
        return {"state": "off", "message": STATE_TEXT["off"], "can_write": False, "age_min": age}
    state = str(st.get("state") or "")
    if state in ("not_set", "old_gas", "token"):
        return {"state": state, "message": str(st.get("error") or STATE_TEXT.get(state, "")), "can_write": False,
                "age_min": age}
    if cache is None:
        if state == "error":
            return {"state": "error", "message": str(st.get("error") or ""), "can_write": False, "age_min": None}
        return {"state": "loading", "message": STATE_TEXT["loading"], "can_write": False, "age_min": None}
    if state == "error":
        return {"state": "error", "message": f"{st.get('error') or 'シートを読めません'}（{age}分前の内容を出しています）",
                "can_write": True, "age_min": age}
    if age is not None and age >= STALE_MIN:
        return {"state": "stale", "message": f"{age}分前の内容です", "can_write": True, "age_min": age}
    return {"state": "ok", "message": "", "can_write": True, "age_min": age}


def _task_out(t: dict, times: dict) -> dict:
    tm = times.get(str(t.get("id")), {})
    return {"id": t.get("id"), "name": t.get("name") or "", "category": t.get("category") or "",
            "status": t.get("status") or "", "due": t.get("due") or "", "due_time": t.get("due_time") or "",
            "do_date": t.get("do_date") or "", "estimate": t.get("estimate"), "done_min": t.get("done_min") or 0,
            "next_step": t.get("next_step") or "", "tier": t.get("tier"), "reasons": list(t.get("reasons") or []),
            "per_day": t.get("per_day"), "pending_done": bool(t.get("pending_done")), "dup": bool(t.get("dup")),
            "measured_today": tm.get("measured", 0), "credited_today": tm.get("credited", 0),
            "unsent_min": tm.get("unsent", 0)}


def _outbox_ids(settings: dict, action: str) -> set[str]:
    return {str(o.get("id")) for o in settings.get(sheet_cache.OUTBOX_KEY) or []
            if o.get("action") == action and o.get("state") in ("pending", "unknown")}


def view(db: Session, now_ts: float | None = None) -> dict:
    """GET /api/sheet/view の中身（読むだけ）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    today = clock.today_str()
    settings = crud.get_all_settings(db)
    cache = sheet_cache.load_cache()
    status = status_of(settings, cache, now_ts)
    data = (cache or {}).get("view") or {}
    day = settings.get(sheet_cache.DAY_KEY) or {}
    times = sheet_time.minutes_by_task(db, today)
    idx = sheet_cache.task_index(cache)
    completing = _outbox_ids(settings, "task_complete")
    # 完了を送ったが断られた・名前が違った（本人の答えが要る）：行を「済み」から戻し、答えが要ることを出す（2026-12-04）
    refused = {str(o.get("id")) for o in settings.get(sheet_cache.OUTBOX_KEY) or []
               if o.get("action") == "task_complete" and o.get("state") in COMPLETE_REFUSED}
    done_today = set(day.get("done_today") or [])
    today_rows = []
    for tid in day.get("order") or []:
        entry = (day.get("tier1") or {}).get(tid)
        if not entry or (entry.get("hidden") and tid not in done_today):
            continue   # しばらく見えない行は外す（朝の値は覚えている：sheet_cache.merge_day）
        base = dict(idx.get(tid) or {"id": tid, "name": entry.get("name"), "category": entry.get("category"),
                                     "due": entry.get("due"), "due_time": entry.get("due_time")})
        row = _task_out(base, times)
        row["name"] = row["name"] or entry.get("name") or ""
        row["reasons"] = list(entry.get("reasons") or row["reasons"])
        row["today_min"] = entry.get("today_min")
        row["urgent"] = sheet_cache.is_urgent(entry)
        row["done"] = (tid in done_today or tid in completing) and tid not in refused
        row["sending"] = tid in completing
        row["complete_refused"] = tid in refused
        tm = row["today_min"]
        row["reached"] = bool(isinstance(tm, (int, float)) and tm > 0 and row["credited_today"] >= tm)
        row["missing"] = tid not in idx and not row["done"]
        today_rows.append(row)
    # 今日アプリで完了にしたが、その日の写しから外れたもの（並びに無い）も「済み」として出す
    for tid in done_today:
        if tid not in (day.get("order") or []) and tid not in refused:
            today_rows.append({"id": tid, "name": "", "done": True, "sending": tid in completing})
    listed = {r["id"] for r in today_rows}
    others = {2: [], 3: []}
    for t in sheet_cache.tasks_of(cache):
        if t["id"] in listed or t["id"] in completing or t.get("tier") not in (1, 2, 3):
            continue
        # 1段目なのに今日の写しに無い（今日の写しを作る前の写し・日付が違う）は2段目の先頭に出す
        others[2 if t.get("tier") in (1, 2) else 3].append({**_task_out(t, times), "complete_refused": t["id"] in refused})
    # スマホで完了にした保留（PC で「完了にする」「まだ」を押して送信待ちに入れたものは出さない）
    answered = completing | _outbox_ids(settings, "task_pending_clear") | done_today
    pending = [p for p in data.get("pending") or [] if isinstance(p, dict) and p.get("id")
               and p.get("id") not in answered]
    asks = [a for a in settings.get(sheet_cache.ASKS_KEY) or [] if a.get("date") == today]
    outbox = [o for o in settings.get(sheet_cache.OUTBOX_KEY) or []]
    need = [{k: o.get(k) for k in ("req_id", "action", "id", "name", "state", "error", "label", "now_name")}
            for o in outbox if o.get("state") in ("unknown", "mismatch", "failed")]
    times_need = sheet_time_needs(db)
    return {
        **status,
        "fetched": (cache or {}).get("fetched") or "",
        "date": data.get("date") or "",
        "today": today,
        # その日の写しが今日のものでない（0時をまたいで読めていない・PC と Apps Script の日付が違う：起こりうること 20・21）
        "day_stale": bool(day) and day.get("date") != today,
        "cap_min": data.get("cap_min"),
        "gas_version": data.get("version") or "",
        "today_tasks": today_rows,
        "tier2": others[2],
        "tier3": others[3],
        "pending": pending,
        "asks": asks,
        # 送信待ちの完了（まだ送れていない）の数。画面はこれがある間だけ速く読み直す（時間の行が長く残るだけでは速くしない）
        "completes_pending": sum(1 for o in outbox if o.get("action") == "task_complete" and o.get("state") == "pending"),
        "outbox_count": sum(1 for o in outbox if o.get("state") == "pending")
        + sum(1 for r in times_need["pending"]),
        "need_answer": need + times_need["answer"],
        "memo_new": data.get("memo_new"),
        "events_error": data.get("events_error") or "",
        "dup_ids": sorted({t["id"] for t in sheet_cache.tasks_of(cache) if t.get("dup")}),
    }


def sheet_time_needs(db: Session) -> dict:
    """結び付きのうち、送る途中のもの（pending）と、本人の答えが要るもの（unknown・mismatch・failed）"""
    rows = db.execute(select(models.SheetTaskTime).where(
        models.SheetTaskTime.state.in_(("pending", "unknown", "mismatch", "failed")))).scalars().all()
    return {"pending": [r for r in rows if r.state == "pending"],
            "answer": [{"kind": "time", "row_id": r.id, "id": r.task_id, "name": r.task_name, "state": r.state,
                        "minutes": r.credited, "date": r.date, "error": r.error} for r in rows if r.state != "pending"]}


def hide_duplicates(google: list[dict], cache: dict | None) -> list[dict]:
    """シートから写した Google の予定を除く。隠すのは、代わりに出すシートの行が写しにあるときだけ（起こりうること 27・28）：
    (1) 予定の印（sheetId）が写しの ID にある
    (2) Google の予定の ID＋日付が、予定タブの行のカレンダーID＋日付と同じ（取り込んだ予定・照合でつないだ予定）
    (3) Google の予定の ID が、やることのカレンダーID と同じ（締切）"""
    if not cache:
        return list(google)
    tasks = sheet_cache.tasks_of(cache)
    events = sheet_cache.events_of(cache)
    ids = {str(t["id"]) for t in tasks} | {str(e.get("id")) for e in events if e.get("id")}
    task_cal = {str(t.get("cal_id")) for t in tasks if t.get("cal_id")}
    event_cal = {(str(e.get("cal_id")), str(e.get("date"))) for e in events if e.get("cal_id")}
    out = []
    for g in google:
        tag = str(g.get("sheetId") or "")
        gid = str(g.get("id") or "")
        if tag and tag in ids:
            continue
        if gid and ((gid, str(g.get("date") or "")) in event_cal or gid in task_cal):
            continue
        out.append(g)
    return out


def sheet_items_between(cache: dict | None, start: str, end: str) -> dict[str, list]:
    """{日付: [シートの予定・締切]}（表示だけ。kind：event＝予定タブの行／due＝やることの締切。
    制限・特例・カメラには使わない）"""
    out: dict[str, list] = {}
    for e in sheet_cache.events_of(cache):
        d = str(e.get("date") or "")
        if not (start <= d <= end):
            continue
        out.setdefault(d, []).append({
            "id": e.get("id") or "", "kind": "event", "title": e.get("name") or e.get("title") or "",
            "category": e.get("category") or "", "start": e.get("start") or "", "end": e.get("end") or "",
            "allday": not e.get("start"), "place": e.get("place") or "", "memo": e.get("memo") or "",
            "status": e.get("status") or ""})
    for t in sheet_cache.tasks_of(cache):
        d = str(t.get("due") or "")
        if not d or not (start <= d <= end):
            continue
        out.setdefault(d, []).append({
            "id": t["id"], "kind": "due", "title": t.get("name") or "", "category": t.get("category") or "",
            "start": t.get("due_time") or "", "end": "", "allday": not t.get("due_time"), "place": "", "memo": "",
            "status": t.get("status") or "", "tier": t.get("tier")})
    for lst in out.values():
        lst.sort(key=lambda x: (not x["allday"], x["start"]))
    return out


def sheet_items_for(cache: dict | None, day: str) -> list:
    return sheet_items_between(cache, day, day).get(day, [])


def calendar_between(db: Session, start: str, end: str) -> tuple[dict[str, list], dict[str, list]]:
    """カレンダー・今日の一覧用：({日付: Google の予定（シートの写しを除く）}, {日付: シートの予定・締切})"""
    cache = sheet_cache.load_cache()
    google = google_events.google_events_between(db, start, end)
    return ({d: hide_duplicates(lst, cache) for d, lst in google.items()}, sheet_items_between(cache, start, end))


def calendar_for(db: Session, day: str) -> tuple[list, list]:
    google, sheet = calendar_between(db, day, day)
    return google.get(day, []), sheet.get(day, [])
