"""シートのやることと PC の計測の結び付き（表 sheet_task_time。2026-12-03 第2段階）。

- 結び付けるのは PC の計測の「勉強」の記録だけ（sessions.record_session が呼ぶ）。
  スマホ（iPhone のタイマー・📱）の記録は結び付けない・シートに足さない（今の決まりと同じ）。
  自動のタイマーの記録・名前の分からない記録も結び付けない（あとで「このやることに付ける」：link_log）
- どのやることか：開始のときに渡された ID（シートの行の ▶・小窓で選んだ）。無ければ、今日やる分（その日の写しの1段目）の
  まだ終わっていないやることのうち、名前がちょうど同じものが1つだけのとき（name_match）
- シートの「やった時間(分)」に足すのは数えた分（席にいた分。2026-12-03 依頼者の決定 4）。送るのは sheet_sync
- 0時をまたいだ計測は記録が2つなので、結び付きも2行（日付ごと）。今日の分は今日の0時以降の分だけ
"""
import unicodedata
import uuid

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import clock, crud, models
from . import sheet_cache

VIA = ("sheet_row", "widget_pick", "name_match", "manual")
OPEN_STATES = ("pending",)                       # 送る
UNSENT_STATES = ("pending", "unknown")           # まだシートに入ったと分かっていない（画面の「送る途中」）
AFTER_DONE_TEXT = "完了にした後の計測なので、アプリにだけ残しました（シートには足しません）"
LINK_DAYS = 1                                    # あとから付けられるのは今日と昨日の記録だけ


def clean_id(raw) -> str:
    """やることの ID の形（Apps Script の idKey_ と同じ：前後の空白を除いて大文字。T のあとに数字だけ）"""
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().upper()
    return text if len(text) <= 20 and text[:1] == "T" and text[1:].isdigit() else ""


def _today_tier1(db: Session, today: str) -> dict:
    day = crud.get_setting(db, sheet_cache.DAY_KEY) or {}
    if day.get("date") != today:
        return {}
    done = set(day.get("done_today") or [])
    return {tid: e for tid, e in (day.get("tier1") or {}).items() if tid not in done and not e.get("hidden")}


def resolve(db: Session, content: str, sheet_task_id: str = "", started_via: str = "",
            today: str | None = None) -> tuple[str, str, str] | None:
    """記録をどのやることに結び付けるか (ID, 名前, started_via)。結び付けないなら None"""
    today = today or clock.today_str()
    tid = clean_id(sheet_task_id)
    if tid:
        name = ""
        entry = (crud.get_setting(db, sheet_cache.DAY_KEY) or {}).get("tier1", {}).get(tid)
        if entry:
            name = entry.get("name") or ""
        if not name:
            name = str(sheet_cache.task_index(sheet_cache.load_cache()).get(tid, {}).get("name") or "")
        via = started_via if started_via in VIA else "sheet_row"
        return tid, (name or str(content or ""))[:200], via
    want = str(content or "").strip()
    if not want:
        return None
    hits = [(i, e) for i, e in _today_tier1(db, today).items() if str(e.get("name") or "").strip() == want]
    if len(hits) != 1:
        return None
    return hits[0][0], str(hits[0][1].get("name") or "")[:200], "name_match"


def completed_ids(db: Session) -> set[str]:
    """アプリで完了にした（今日の済み・完了を送る途中）やることの ID"""
    day = crud.get_setting(db, sheet_cache.DAY_KEY) or {}
    done = set(day.get("done_today") or [])
    done |= {str(o.get("id")) for o in crud.get_setting(db, sheet_cache.OUTBOX_KEY) or []
             if o.get("action") == "task_complete" and o.get("state") in ("pending", "unknown", "mismatch", "failed")}
    return done


def link_logs(db: Session, logs: list, task_id: str, task_name: str, started_via: str,
              now_ts: float | None = None) -> list[models.SheetTaskTime]:
    """記録（activity_log の行。flush 済み）を、やること task_id に結び付ける（1記録1行）。数えた分が0なら送らない（local）。
    もう完了にしたやること（完了の直後に届いた記録）は、アプリにだけ残す（local。完了の実際(分)はもう決まっている。
    シートの行は完了のタブへ移っているので足せない：2026-12-03 点検 4）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    after_done = task_id in completed_ids(db)
    out = []
    for log in logs:
        credited = int(log.minutes or 0) if log.credited_minutes is None else int(log.credited_minutes)
        state = "pending" if credited > 0 and not after_done else "local"
        row = models.SheetTaskTime(log_id=log.id, task_id=task_id, task_name=task_name, date=str(log.date)[:10],
                                   minutes=int(log.minutes or 0), credited=credited, started_via=started_via,
                                   req_id=uuid.uuid4().hex, state=state, tries=0, created_ts=now_ts,
                                   error=AFTER_DONE_TEXT if after_done else "")
        db.add(row)
        out.append(row)
    db.flush()
    return out


def minutes_on(db: Session, task_id: str, day: str) -> tuple[int, int]:
    """そのやることのその日の (計測した分, 数えた分)。完了の実際(分)に含めた分も入れる（アプリで計測した分）"""
    m, c = db.execute(select(func.coalesce(func.sum(models.SheetTaskTime.minutes), 0),
                             func.coalesce(func.sum(models.SheetTaskTime.credited), 0))
                      .where(models.SheetTaskTime.task_id == task_id, models.SheetTaskTime.date == day)).one()
    return int(m), int(c)


def minutes_by_task(db: Session, day: str) -> dict[str, dict]:
    """その日の、やることごとの {measured, credited, unsent}（unsent：まだシートに入ったと分かっていない数えた分）"""
    out: dict[str, dict] = {}
    for r in db.execute(select(models.SheetTaskTime).where(models.SheetTaskTime.date == day)).scalars():
        d = out.setdefault(r.task_id, {"measured": 0, "credited": 0, "unsent": 0})
        d["measured"] += int(r.minutes or 0)
        d["credited"] += int(r.credited or 0)
        if r.state in UNSENT_STATES:
            d["unsent"] += int(r.credited or 0)
    return out


def _sum_credited(db: Session, task_id: str, cond) -> int:
    return int(db.execute(select(func.coalesce(func.sum(models.SheetTaskTime.credited), 0))
                          .where(models.SheetTaskTime.task_id == task_id, cond)).scalar() or 0)


def never_sent():
    """一度も送っていない pending（シートに入っていないと分かっている。完了の実際(分)に含めてよい＝merged にできる）"""
    return and_(models.SheetTaskTime.state == "pending", func.coalesce(models.SheetTaskTime.tries, 0) == 0)


def in_flight():
    """1回以上送った pending（足せたか分からない途中。完了の前に同じ req_id で送り直す）"""
    return and_(models.SheetTaskTime.state == "pending", func.coalesce(models.SheetTaskTime.tries, 0) > 0)


def unsent_minutes(db: Session, task_id: str, fetched_ts: float | None = None) -> int:
    """完了の実際(分)の初期値に足す数えた分：一度も送っていない分と、写しを読んだ後（fetched_ts）に送れた分
    （写しのやった時間にまだ入っていない）。足せたか分からない分（unknown・送る途中）は入れない（二重にしない：点検 3）"""
    cond = never_sent()
    if fetched_ts is not None:
        cond = or_(cond, and_(models.SheetTaskTime.state == "sent", models.SheetTaskTime.last_try > float(fetched_ts)))
    return _sum_credited(db, task_id, cond)


def in_flight_minutes(db: Session, task_id: str) -> int:
    return _sum_credited(db, task_id, in_flight())


def unknown_minutes(db: Session, task_id: str) -> int:
    """足せたか分からない（unknown）数えた分。完了には含めず、「答えが要るもの」に残す"""
    return _sum_credited(db, task_id, models.SheetTaskTime.state == "unknown")


def history(db: Session, task_id: str) -> dict:
    """そのやることにかけた時間の履歴（日ごと・合計。計測した分と数えた分を並べる）"""
    rows = db.execute(select(models.SheetTaskTime).where(models.SheetTaskTime.task_id == task_id)
                      .order_by(models.SheetTaskTime.date, models.SheetTaskTime.id)).scalars().all()
    days: dict[str, dict] = {}
    for r in rows:
        d = days.setdefault(r.date, {"date": r.date, "measured": 0, "credited": 0})
        d["measured"] += int(r.minutes or 0)
        d["credited"] += int(r.credited or 0)
    return {"id": task_id,
            "rows": [{"id": r.id, "date": r.date, "name": r.task_name, "minutes": r.minutes, "credited": r.credited,
                      "via": r.started_via, "state": r.state, "error": r.error} for r in rows],
            "days": list(days.values()),
            "measured": sum(int(r.minutes or 0) for r in rows), "credited": sum(int(r.credited or 0) for r in rows)}


def linked_today(db: Session, today: str | None = None) -> list[str]:
    """今日の記録が結び付いているやることの ID（問いを調べる相手）"""
    today = today or clock.today_str()
    return [r[0] for r in db.execute(select(models.SheetTaskTime.task_id).where(models.SheetTaskTime.date == today)
                                     .distinct()).all()]


def note_asks(db: Session, task_ids: list[str], today: str | None = None) -> list[dict]:
    """記録を結び付けたあとの問い（settings.sheet_asks に足す。足したものを返す。呼ぶのは sheet_sync.update_asks だけ：
    写しの読み直し・答えと同じロックの中で書く。2026-12-03 点検 5）：
    - 今日の分（必要時間が上限を超えて1段目に入ったもの）：今日の数えた分が今日の分に達したら「全部終わった？」
    - 締切が今日・期限切れ：記録したら「終わった？」（終わったか終わっていないかの2択）
    同じやることはその日に1回だけ（答えたら sheet_day.asked に入る）"""
    today = today or clock.today_str()
    day = crud.get_setting(db, sheet_cache.DAY_KEY) or {}
    if day.get("date") != today:
        return []
    asks = list(crud.get_setting(db, sheet_cache.ASKS_KEY) or [])
    asks = [a for a in asks if a.get("date") == today]
    have = {a.get("id") for a in asks} | set(day.get("asked") or []) | set(day.get("done_today") or [])
    added = []
    for tid in dict.fromkeys(task_ids):
        entry = (day.get("tier1") or {}).get(tid)
        if not entry or entry.get("hidden") or tid in have:
            continue
        today_min = entry.get("today_min")
        kind = ""
        if isinstance(today_min, (int, float)) and today_min > 0:
            if minutes_on(db, tid, today)[1] >= today_min:
                kind = "today_min"
        elif sheet_cache.is_urgent(entry):
            kind = "urgent"
        if kind:
            a = {"id": tid, "name": entry.get("name") or "", "kind": kind, "date": today,
                 "at": clock.now().strftime("%H:%M"), "today_min": today_min}
            asks.append(a)
            added.append(a)
    if added:
        crud.set_setting(db, sheet_cache.ASKS_KEY, asks)
    return added


def record_link(db: Session, logs: list, *, content: str, sheet_task_id: str = "", started_via: str = "",
                today: str | None = None) -> list[models.SheetTaskTime]:
    """sessions.record_session から：記録を結び付ける（結び付くなら）。問いは sheet_sync の裏のループが足す（1か所）"""
    hit = resolve(db, content, sheet_task_id, started_via, today)
    if hit is None or not logs:
        return []
    return link_logs(db, logs, *hit)


def link_log(db: Session, log_id: int, task_id: str, task_name: str = "") -> models.SheetTaskTime:
    """あとから PC の記録をやることに付ける（manual。今日と昨日の勉強の記録だけ。iPhone の記録・すでに付いている記録は不可）。
    ValueError の文は画面にそのまま出す"""
    tid = clean_id(task_id)
    if not tid:
        raise ValueError("やることの ID の形が違います")
    log = db.get(models.ActivityLog, int(log_id))
    if log is None:
        raise ValueError("その記録はありません")
    today = clock.today_str()
    if str(log.date)[:10] < clock.shift_day(today, -LINK_DAYS):
        raise ValueError("付けられるのは今日と昨日の記録だけです")
    if "勉強" not in (log.category or ""):
        raise ValueError("付けられるのは勉強の記録だけです")
    if (log.bgm or "") == "スマホ" or str(log.content or "").startswith("📱"):
        raise ValueError("スマホのタイマーの記録はシートに足しません")
    if db.execute(select(models.SheetTaskTime.id).where(models.SheetTaskTime.log_id == log.id)).first():
        raise ValueError("この記録はもうやることに付いています")
    name = task_name or str(sheet_cache.task_index(sheet_cache.load_cache()).get(tid, {}).get("name") or "")
    return link_logs(db, [log], tid, name[:200], "manual")[0]


def linkable_logs(db: Session, today: str | None = None) -> list[dict]:
    """あとからやることに付けられる記録（今日と昨日の PC の勉強の記録で、まだどのやることにも付いていないもの。新しい順）"""
    today = today or clock.today_str()
    since = clock.shift_day(today, -LINK_DAYS)
    linked = select(models.SheetTaskTime.log_id).where(models.SheetTaskTime.log_id.is_not(None))
    rows = db.execute(select(models.ActivityLog).where(
        models.ActivityLog.date >= since, models.ActivityLog.category.contains("勉強"),
        models.ActivityLog.id.not_in(linked)).order_by(models.ActivityLog.date.desc())).scalars().all()
    out = []
    for r in rows:
        if (r.bgm or "") == "スマホ" or str(r.content or "").startswith("📱"):
            continue
        out.append({"log_id": r.id, "date": str(r.date)[:10], "at": str(r.date)[11:16], "content": r.content or "",
                    "minutes": int(r.minutes or 0),
                    "credited": int(r.minutes or 0) if r.credited_minutes is None else int(r.credited_minutes)})
    return out
