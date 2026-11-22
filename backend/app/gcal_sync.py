"""Google連携（Apps Script中継）。

仕組み（docs/SETUP_GOOGLE_SYNC.md 参照）：
- ユーザーのGoogleアカウントに貼った Apps Script（gas/gas_bridge.gs）のURLへ
  バックエンドがPOSTし、専用カレンダー「FocusCafe」に予定を書き込む
  → Googleカレンダー公式アプリでスマホからも見られる。
- スマホのページ・iPhoneのショートカットは同じURLへ勉強記録を送り、Apps Script の受け取り箱にためる
  → このモジュールが Apps Script の phone_sync を定期的に呼び、受け取り箱の中身を phone_inbox に渡して
    勉強記録にする（Googleドライブのファイル経由の取り込みは 2026-11 に廃止）。
- Apps Script との通信は http_json（時間切れ付き）。失敗は 502 にして gcal_status に残す

同期対象（今日から28日ぶん）：大学の授業（祝日・振替・休講を反映）／単発予定／
未完了課題の期限（終日イベント）。イベントは説明欄の fcid: タグで管理し、
同期のたびに範囲内を入れ替えるので二重登録されない（入れ替えは Apps Script 側で「作ってから古いものを消す」）。
"""
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import clock, crud, http_json, jobs_api, loops, models, phone_inbox, policy
from .database import SessionLocal, get_db
from .life_api import briefing, day_info
from .life_assignments import tag_icon
from .services import google_events, quota

router = APIRouter()
logger = logging.getLogger(__name__)

SYNC_DAYS = 28          # 何日先まで同期するか
POLL_SECONDS = 300      # Google の予定の読み取りの間隔（5分）
AUTO_SYNC_SECONDS = 6 * 3600  # カレンダー自動同期の間隔
PHONE_POLL_SECONDS = 30       # iPhone のタイマー・受け取り箱の確認の間隔
GAS_TIMEOUT = 60              # Apps Script の1回の呼び出しの待ち時間の上限（秒）


def ensure_gcal_defaults(db: Session) -> None:
    if crud.ensure_defaults(db, (
        ("gas_url", ""),
        ("gas_token", ""),
        ("gcal_enabled", False),
        ("gcal_status", {}),
        ("phone_last_ts", 0),
        # --- 何をGoogleカレンダーへ送るか（アプリのGoogle連携設定で変更） ---
        ("gcal_class_mode", "summary"),   # summary=1日1件「○曜日課」/ detail=コマごと / none=送らない
        ("gcal_send_events", True),       # 📌単発予定
        ("gcal_send_assignments", True),  # 📚課題の期限（終日）
        ("gcal_send_jobs", True),         # 💼就活の日程
        ("gcal_send_board", True),        # 📋課題ボード（全課題の進捗一覧を今日の終日イベントに）
        ("gcal_send_today", True),        # 📌やること（mustdo・締切近課題・AIプランを今日の終日イベントに）
    )):
        db.commit()


def _set_status(db: Session, **kw) -> None:
    """gcal_status（画面の「状態」）を書き換えてすぐ commit する（失敗して例外で抜ける前の記録も残すため）"""
    crud.merge_setting(db, "gcal_status", **kw)
    db.commit()


GAS_MISSING = "Apps ScriptのURLとトークンを設定してください"


def _credentials(settings: dict) -> tuple[str, str] | None:
    """Apps Script の (URL, 合言葉)。どちらかが空なら None（「設定済みか」の判定はすべてこれを使う）"""
    url = (settings.get("gas_url") or "").strip()
    token = (settings.get("gas_token") or "").strip()
    return (url, token) if url and token else None


def _configured(settings: dict) -> bool:
    """Google 連携が有効で、Apps Script の URL と合言葉が入っているか"""
    return bool(settings.get("gcal_enabled")) and _credentials(settings) is not None


def _gas_target(settings: dict, detail: str = GAS_MISSING + "（docs/SETUP_GOOGLE_SYNC.md 参照）") -> tuple[str, str]:
    """Apps Script の (URL, 合言葉)。どちらかが空なら 400"""
    cred = _credentials(settings)
    if cred is None:
        raise HTTPException(status_code=400, detail=detail)
    return cred


# ---------- 同期するイベントの組み立て ----------
DAY_NAMES = clock.WEEKDAY_JA   # 月=0 … 日=6


def _note_line(note: str | None) -> str:
    """説明欄の「メモ: …」の行（メモが空なら何も付けない）"""
    return f"\nメモ: {note}" if (note or "").strip() else ""


def _timed(key: str, title: str, day: str, start: str, end: str, desc: str) -> dict:
    return {"key": key, "title": title, "start": f"{day}T{start}:00", "end": f"{day}T{end}:00",
            "allday": False, "desc": desc}


def _allday(key: str, title: str, start: str, end: str, desc: str) -> dict:
    return {"key": key, "title": title, "start": start, "end": end, "allday": True, "desc": desc}


def _class_events(db: Session, today, days: int, start: str, end: str, class_mode: str) -> list:
    """🎓 授業（大学カテゴリ・有効のみ。祝日・振替・休講を反映）：
    summary=1日1件「○曜日課」/ detail=コマごと / none=送らない"""
    if class_mode == "none":
        return []
    uni_by_wd: dict[int, list] = {}
    for b in db.execute(
        select(models.ScheduleBlock)
        .where(models.ScheduleBlock.enabled == True,  # noqa: E712
               models.ScheduleBlock.category == "大学")
    ).scalars().all():
        uni_by_wd.setdefault(b.weekday, []).append(b)

    cancelled: dict[str, set] = {}
    for c in db.execute(
        select(models.ScheduleCancellation)
        .where(models.ScheduleCancellation.date >= start,
               models.ScheduleCancellation.date <= end)
    ).scalars().all():
        cancelled.setdefault(c.date, set()).add(c.block_id)

    events = []
    for i in range(days + 1):
        d = (today + timedelta(days=i)).isoformat()
        info = day_info(db, d)
        blocks = sorted(
            (b for b in uni_by_wd.get(info["effective_weekday"], [])
             if b.id not in cancelled.get(d, set())),
            key=lambda b: b.start,
        )
        if not blocks:
            continue
        if class_mode == "detail":
            for b in blocks:
                events.append(_timed(f"sch-{b.id}-{d}", f"🎓 {b.title}", d, b.start, b.end,
                                     "時間割" + ("（振替）" if info["override"] else "")
                                     + (f"\n教室: {b.room}" if b.room else "")))
        else:  # summary：その日の授業をまとめて1件の終日イベントに
            wd = DAY_NAMES[info["effective_weekday"]]
            lines = [f"{b.start}〜{b.end} {b.title}"
                     + (f"（{b.room}）" if b.room else "") for b in blocks]
            events.append(_allday(f"schday-{d}",
                                  f"🎓 {wd}曜日課（{len(blocks)}コマ）" + ("・振替" if info["override"] else ""),
                                  d, d, "\n".join(lines)))
    return events


def _single_events(db: Session, start: str, end: str) -> list:
    """📌 単発予定（全カテゴリ）"""
    return [_timed(f"ev-{ev.id}", f"📌 {ev.title}", ev.date, ev.start, ev.end,
                   f"単発予定（{ev.category}）" + _note_line(ev.note))
            for ev in db.execute(
                select(models.LifeEvent)
                .where(models.LifeEvent.date >= start, models.LifeEvent.date <= end)
            ).scalars().all()]


def _due_events(db: Session, start: str, end: str) -> list:
    """📚 未完了課題の期限（終日）。
    Notion から取り込んだ項目の期限は送らない（2026-11-08 依頼者の決定。Notion 側で見られるため、二重に出さない）"""
    return [_allday(f"asg-{a.id}", f"📌 期限: {a.title}", a.due_date, a.due_date,
                    f"進捗 {a.progress}%" + _note_line(a.note))
            for a in db.execute(
                select(models.Assignment)
                .where(models.Assignment.source != models.SOURCE_NOTION,
                       models.Assignment.progress < 100,
                       models.Assignment.due_date != "",
                       models.Assignment.due_date >= start,
                       models.Assignment.due_date <= end)
            ).scalars().all()]


def _board_event(db: Session, today, start: str) -> dict:
    """📋 課題ボード（全未完了課題の状態を「今日」の終日イベント1件に集約。
    スマホのGoogleカレンダーを開けば課題の進捗・メモがいつでも見られる）"""
    rows = db.execute(
        select(models.Assignment)
        .where(models.Assignment.source != models.SOURCE_NOTION,   # Notion の項目は送らない（期限と同じ）
               models.Assignment.progress < 100, models.Assignment.due_date != "")
        .order_by(models.Assignment.due_date, models.Assignment.id)
    ).scalars().all()
    lines = []
    for a in rows:
        dleft = clock.days_until(a.due_date, today)
        if dleft is None:
            left = a.due_date
        else:
            left = "今日締切！" if dleft <= 0 else f"あと{dleft}日"
        line = f"・{tag_icon(a.category)} {a.title}｜{a.progress}%｜{left}（{a.due_date}）"
        if (a.note or "").strip():
            line += f"\n　　メモ: {a.note.strip()}"
        lines.append(line)
    return _allday("asg-board", f"📋 期限ボード（未完了{len(rows)}件）", start, start,
                   ("\n".join(lines) if lines else "期限のある項目はありません 🎉")
                   + "\n\n（iPhoneのショートカット『課題メモ』で進捗・メモを更新できます）")


def _today_plan_event(db: Session, start: str) -> dict:
    """📌 やること（スマホからも「今日の全部」が見える終日イベント）"""
    b = briefing(db)
    parts = []
    if b["mustdo"]:
        parts.append("🔴 今日の必須（未完了）:\n" + "\n".join(f"・{x}" for x in b["mustdo"]))
    own = [a for a in b["assignments"] if a.get("source") != models.SOURCE_NOTION]   # Notion の項目は送らない
    if own:
        asg_lines = []
        for a in own:
            left = "今日締切！" if a["daysLeft"] <= 0 else f"あと{a['daysLeft']}日"
            asg_lines.append(f"・{a['title']}（{left}・{a['progress']}%）")
        parts.append("📌 期限が近い項目:\n" + "\n".join(asg_lines))
    if b["events"]:
        parts.append("📌 今日の予定:\n" + "\n".join(
            f"・{e['start']}〜{e['end']} {e['title']}" for e in b["events"]))
    today_jobs = [j for j in b["jobs"] if j["date"] == start
                  or (j.get("endDate") and j["date"] <= start <= j["endDate"])]
    if today_jobs:
        parts.append("💼 今日の就活:\n" + "\n".join(
            f"・{j.get('company', '')} {j['label']}".strip() for j in today_jobs))
    stx = b["study"]
    parts.append(f"⏱ 勉強: 目標{stx['target_min']}分（昨日{stx['yesterday_min']}分）")
    if b.get("ai_plan"):
        parts.append("🤖 今日のプラン:\n" + b["ai_plan"])
    return _allday("today-plan", "📌 やること", start, start, "\n\n".join(parts))


def _job_events(db: Session, start: str, end: str) -> list:
    """💼 就活の日程（説明会・面接・インターン期間）"""
    events = []
    for je in jobs_api.events_between(db, start, end):
        title = f"💼 {je.get('company', '')} {je['label']}".strip()
        if je.get("choice"):
            title += f"（第{je['choice']}希望）"
        if je.get("company"):
            desc = (f"就活（優先度: {je.get('priorityLabel', '中')}"
                    f" / 状況: {je.get('status', '')}）")
        else:
            desc = "就活（会社に紐づかない予定）"
        if je["start"] and je["end"] and not je["endDate"]:
            events.append(_timed(f"job-{je['id']}", title, je["date"], je["start"], je["end"], desc))
        else:
            events.append(_allday(f"job-{je['id']}", title, je["date"], je["endDate"] or je["date"], desc))
    return events


def build_events(db: Session, days: int = SYNC_DAYS) -> tuple[list, str, str]:
    """Googleカレンダーへ送る予定（今日から days 日ぶん）。何を送るかは settings の gcal_* で決まる"""
    today = clock.today()
    start = today.isoformat()
    end = (today + timedelta(days=days)).isoformat()
    settings = crud.get_all_settings(db)
    events = _class_events(db, today, days, start, end, settings.get("gcal_class_mode") or "summary")
    if settings.get("gcal_send_events", True):
        events += _single_events(db, start, end)
    if settings.get("gcal_send_assignments", True):
        events += _due_events(db, start, end)
    if settings.get("gcal_send_board", True):
        events.append(_board_event(db, today, start))
    if settings.get("gcal_send_today", True):
        events.append(_today_plan_event(db, start))
    if settings.get("gcal_send_jobs", True):
        events += _job_events(db, start, end)
    return events, start, end


def _post_gas(url: str, payload: dict) -> dict:
    """Apps Script へ送って返事（dict）を受け取る。失敗は http_json.HttpError（テストではこれを差し替える）"""
    r = http_json.post(url, payload, timeout=GAS_TIMEOUT)
    if not isinstance(r, dict):
        raise http_json.HttpError("Apps Script の返事の形が違います")
    return r


def _call_gas(db: Session, url: str, payload: dict, status_key: str, what: str) -> dict:
    """Apps Script を呼ぶ。つながらない・失敗の返事は gcal_status[status_key] に残して 502"""
    try:
        r = _post_gas(url, payload)
    except http_json.HttpError as e:
        _set_status(db, **{status_key: f"{what}に失敗: {e}"})
        raise HTTPException(status_code=502, detail=f"Apps Scriptへの接続に失敗しました: {e}")
    if not r.get("ok"):
        err = str(r.get("error") or "")
        if err == "unknown action":
            err = "Apps Script が古いです。gas/gas_bridge.gs を貼り直して再デプロイしてください"
        _set_status(db, **{status_key: f"Apps Script側エラー: {err}"})
        raise HTTPException(status_code=502, detail=f"Apps Script側エラー: {err}")
    return r


def push_calendar(db: Session) -> dict:
    """予定をGoogleカレンダー（FocusCafeカレンダー）へ反映する。
    記録するのは Apps Script が実際に作れた件数（created）。作れなかった件数（failed）があれば error に残す
    （Apps Script は作れなかった予定の古い分を消さずに残す）"""
    ensure_gcal_defaults(db)
    settings = crud.get_all_settings(db)
    url, token = _gas_target(settings)
    events, start, end = build_events(db)
    r = _call_gas(db, url, {"token": token, "action": "sync_events",
                            "range_start": start, "range_end": end, "events": events}, "error", "同期")
    created = int(r.get("created") or 0)
    failed = int(r.get("failed") or 0)
    now_str = clock.now().strftime("%Y-%m-%d %H:%M")
    _set_status(db, last_sync=now_str, pushed=created, push_failed=failed,
                error=(f"{failed}件の予定を作れませんでした（前の内容を残しています）" if failed else None))
    return {"ok": True, "pushed": created, "sent": len(events), "failed": failed, "range": f"{start}〜{end}"}


# ---------- Googleメインカレンダーの読み取り（表示専用） ----------
GOOGLE_PULL_BACK_DAYS = 7      # 何日前から
GOOGLE_PULL_AHEAD_DAYS = 62    # 何日先まで
GOOGLE_PULL_KEY = "gcal_google_pull"   # 最後に読み取った時刻・範囲・カレンダー名（settings）。予定は google_events テーブル


def _clean_google_event(raw: dict) -> dict | None:
    """Apps Script から来た1件を表示用の形に整える（不正なものは None）"""
    if not isinstance(raw, dict):
        return None
    date = clock.norm_ymd(raw.get("date"), "")
    if not date:
        return None
    end_date = clock.norm_ymd(raw.get("endDate"), date)
    if end_date < date:
        end_date = date
    allday = bool(raw.get("allday"))
    return {
        "id": str(raw.get("id") or ""),
        "title": str(raw.get("title") or "").strip() or "(無題)",
        "allday": allday,
        "date": date,
        "endDate": end_date,
        "start": "" if allday else (policy.norm_hm(raw.get("start")) or ""),
        "end": "" if allday else (policy.norm_hm(raw.get("end")) or ""),
        "location": str(raw.get("location") or "").strip(),
        # 作成日時（"YYYY-MM-DDTHH:MM:SS"）。面接などの特例は「開始24時間以上前に作成」が条件（gate_api）
        "created": str(raw.get("created") or "")[:19],
        # 繰り返しの予定か・自分が作った予定か（Apps Script 2026-11-07a 以降。古い版は None＝特例にしない）
        "recurring": raw["recurring"] if isinstance(raw.get("recurring"), bool) else None,
        "ownedByMe": raw["ownedByMe"] if isinstance(raw.get("ownedByMe"), bool) else None,
    }


def pull_google_events(db: Session) -> dict:
    """メインカレンダーの予定を Apps Script 経由で取り、settings に保存する（読み取り専用）"""
    ensure_gcal_defaults(db)
    settings = crud.get_all_settings(db)
    url, token = _gas_target(settings)
    today = clock.today()
    start = (today - timedelta(days=GOOGLE_PULL_BACK_DAYS)).isoformat()
    end = (today + timedelta(days=GOOGLE_PULL_AHEAD_DAYS)).isoformat()
    r = _call_gas(db, url, {"token": token, "action": "list_events", "range_start": start, "range_end": end},
                  "pull_error", "取り込み")
    events = []
    for raw in r.get("events") or []:
        ev = _clean_google_event(raw)
        if ev is not None:
            events.append(ev)
    events.sort(key=lambda x: (x["date"], x["start"]))
    now_str = clock.now().strftime("%Y-%m-%d %H:%M")
    # 読み取った範囲の予定をまるごと入れ替える（Google 側で消された予定を残さない）
    db.execute(delete(models.GoogleEvent))
    for ev in events:
        db.add(models.GoogleEvent(event_id=ev["id"], title=ev["title"], allday=ev["allday"], date=ev["date"],
                                  end_date=ev["endDate"], start=ev["start"], end=ev["end"],
                                  location=ev["location"], created=ev["created"],
                                  recurring=ev["recurring"], owned_by_me=ev["ownedByMe"]))
    crud.set_setting(db, GOOGLE_PULL_KEY, {"fetched": now_str, "start": start, "end": end,
                                           "calendar": str(r.get("calendar") or "")})
    _set_status(db, last_pull=now_str, pulled=len(events), pull_error=None)   # 予定の入れ替えと一緒に commit
    return {"ok": True, "pulled": len(events), "range": f"{start}〜{end}",
            "calendar": str(r.get("calendar") or "")}


# スマホ用ページに送る一覧の上限（Apps Script の ScriptProperties は1件 9KB までのため）
PHONE_LIST_LIMIT = {"roulette": 40, "due": 25, "events": 20}


def build_phone_choices(db: Session) -> dict:
    """スマホ用ページに渡す内容：スタートの選択肢（小窓と同じ）＋「予定・課題を見る」の中身。
    must / habits / roulette は従来の choices.json と同じ形（ショートカット互換）"""
    td = quota.todo_today(db)
    today = clock.today()
    t = today.isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()

    roulette = [a.title for a in db.execute(
        select(models.Assignment)
        .where(models.Assignment.progress < 100, models.Assignment.enabled == True)  # noqa: E712
        .order_by(models.Assignment.focus.desc(), models.Assignment.id)
    ).scalars().all()][:PHONE_LIST_LIMIT["roulette"]]

    due = []
    for a in db.execute(
        select(models.Assignment)
        .where(models.Assignment.progress < 100, models.Assignment.due_date != "")
        .order_by(models.Assignment.due_date, models.Assignment.id)
    ).scalars().all()[:PHONE_LIST_LIMIT["due"]]:
        due.append({"title": a.title, "due": a.due_date, "left": clock.days_until(a.due_date, today),
                    "progress": a.progress, "icon": tag_icon(a.category)})

    events = []
    for d in (t, tomorrow):
        for ev in db.execute(
            select(models.LifeEvent).where(models.LifeEvent.date == d)
            .order_by(models.LifeEvent.start)
        ).scalars().all():
            events.append({"date": d, "start": ev.start or "", "end": ev.end or "",
                           "title": ev.title, "google": False, "done": bool(ev.done)})
        for ev in google_events.google_events_for(db, d):
            events.append({"date": d, "start": ev.get("start") or "", "end": ev.get("end") or "",
                           "title": ev.get("title") or "", "google": True, "done": False})
    events.sort(key=lambda e: (e["date"], e["start"] or "00:00"))

    # done＝完了（full）。started＝着手（今日の計測の合計が5分以上・規定未満。完了ではない）
    habit_rows = [{"title": h["title"], "start": h["start"], "end": h["end"], "done": h["done"],
                   "started": h.get("level") == "min" and not h["done"], "record_only": bool(h.get("record_only"))}
                  for h in td["habits"]]
    return {
        "updated": clock.now().strftime("%Y-%m-%d %H:%M"),
        "date": t,
        "must": [m["title"] for m in td["must"] if not m["checked"]],
        "must_all": [{"title": m["title"], "done": bool(m["checked"]), "due": m["due"]}
                     for m in td["must"]],
        # habits：スマホのページの「何をやる？」の選択肢（古いページは「今日の習慣」の表示にも使う）。
        # 解放の条件に入る習慣はスマホから始められないので入れない（記録だけの習慣だけ。2026-11-09 依頼者の決定 B）
        "habits": [h for h in habit_rows if h["record_only"]],
        # habits_all：「今日の習慣」の表示用（全部。gas_bridge.gs 2026-11-09a 以降が使う）
        "habits_all": habit_rows,
        "roulette": roulette,
        "due": due,
        "events": events[:PHONE_LIST_LIMIT["events"]],
    }


# ---------- iPhone のタイマーと受け取り箱（Apps Script に直接問い合わせ。約30秒ごと） ----------
_PHONE_TIMER = {"running": False, "task": "", "started_ms": 0}


def phone_timer_state() -> dict:
    """iPhone で動いているタイマー（アプリの表示用）。elapsed は PC 側の時計で補正"""
    if not _PHONE_TIMER["running"]:
        return {"running": False, "task": "", "elapsed_sec": 0}
    elapsed = int(clock.timestamp() - _PHONE_TIMER["started_ms"] / 1000)
    started_at = _PHONE_TIMER["started_ms"] / 1000 if _PHONE_TIMER["started_ms"] else None   # 始めた時刻（UNIX 秒）
    return {"running": True, "task": _PHONE_TIMER["task"], "elapsed_sec": max(0, elapsed), "started_at": started_at}


def phone_sync_once(db: Session, pc_timer=None, pc_stop=None) -> dict:
    """Apps Script の phone_sync を1回呼び、タイマー状態の更新と受け取り箱の取り込みを行う。
    pc_timer：PC 側の計測状態を返す関数（スマホ用ページに見せる）、pc_stop：スマホからの「PC の計測を止めて記録」を
    実行する関数（どちらも widget_api のもの。呼ぶ側が渡す）。つながらない・失敗の返事は 502"""
    settings = crud.get_all_settings(db)
    url, token = _gas_target(settings, GAS_MISSING)
    pc = {"running": False}
    if pc_timer is not None:
        try:
            pc = pc_timer()
        except Exception:
            logger.exception("PC の計測状態を読めません（スマホには「計測なし」と見せます）")
    # スマホ用ページの選択肢・予定・課題も一緒に送る（スマホのページがいつ開かれても最新になるように）
    try:
        choices = build_phone_choices(db)
    except Exception:
        logger.exception("スマホ用ページの選択肢を作れません（今回は送りません）")
        db.rollback()
        choices = None
    r = _call_gas(db, url, {"token": token, "action": "phone_sync", "pc_timer": pc, "choices": choices},
                  "phone_error", "iPhone の記録の確認")
    # スマホから「PC の計測を止めて記録」が来ていたら実行
    if r.get("cmd") == "pc_stop" and pc_stop is not None:
        try:
            pc_stop()
        except Exception:
            logger.exception("スマホからの「PC の計測を止める」を実行できませんでした")
    t = r.get("timer") or {}
    _PHONE_TIMER.update({"running": bool(t.get("running")), "task": str(t.get("task") or ""),
                         "started_ms": int(t.get("started") or 0)})
    # 習慣のタイマーはスマホから始められない（決定 B）。スマホのページの自由入力などで始めても、PC には計測中と見せず、
    # 断ったことを状態（gcal_status.phone_refused）に残す。終わったときの記録は phone_inbox が断る
    if _PHONE_TIMER["running"] and quota.strip_phone_prefix(_PHONE_TIMER["task"]) in quota.gate_habit_titles(db, clock.today_str()):
        _set_status(db, phone_refused={"at": clock.now().strftime("%Y-%m-%d %H:%M"), "task": _PHONE_TIMER["task"],
                                       "reason": "習慣のタイマーはスマホから始められません（PC の前で始めてください）"})
        _PHONE_TIMER.update({"running": False, "task": "", "started_ms": 0})
    result = phone_inbox.import_items(db, r.get("inbox") or [])
    # スマホのタイマーは記録のみ（習慣の完了判定は PC 側のタイマーだけ。合言葉漏えい対策）
    return {"ok": True, "timer": phone_timer_state(), "added": result.added, "failed": len(result.failed)}


def phone_poll_once(pc_timer=None, pc_stop=None) -> None:
    """iPhone のスタート/ストップ・受け取り箱を1回確認する（失敗は gcal_status.phone_error に残す）"""
    with SessionLocal() as db:
        if not _configured(crud.get_all_settings(db)):
            return
        try:
            phone_sync_once(db, pc_timer, pc_stop)
        except HTTPException as e:
            db.rollback()
            _set_status(db, phone_error=str(e.detail))
        except Exception as e:   # 取り込み中の想定外エラーも画面で見えるようにする
            db.rollback()
            _set_status(db, phone_error=f"取り込みエラー: {type(e).__name__}: {str(e)[:160]}")
            raise   # loops.run_forever が記録する
        else:
            if (crud.get_setting(db, "gcal_status") or {}).get("phone_error"):
                _set_status(db, phone_error=None)


def phone_poll_loop(pc_timer=None, pc_stop=None) -> None:
    """iPhone のスタート/ストップを即反映するための短い間隔のループ（20秒後から30秒ごと）"""
    loops.run_forever(20, PHONE_POLL_SECONDS, lambda: phone_poll_once(pc_timer, pc_stop), name="iPhone の確認")


# ---------- バックグラウンド（カレンダー自動同期＋メインカレンダーの読み取り） ----------
class _CalendarPoller:
    """5分ごとに呼ばれる。6時間ごとに FocusCafe カレンダーへ送り、毎回メインカレンダーを読む。
    送るのと読むのは別々に失敗を扱う（片方の失敗でもう片方を止めない）"""

    def __init__(self):
        self.last_push = 0.0

    def __call__(self) -> None:
        with SessionLocal() as db:
            ensure_gcal_defaults(db)
            if not _configured(crud.get_all_settings(db)):
                return
            if clock.timestamp() - self.last_push > AUTO_SYNC_SECONDS:
                try:
                    push_calendar(db)
                    self.last_push = clock.timestamp()
                except HTTPException as e:
                    self.last_push = clock.timestamp()  # 失敗してもすぐ再試行しない（理由は gcal_status に記録済み）
                    logger.warning("Google カレンダーへの同期: %s", e.detail)
                except Exception:
                    db.rollback()
                    logger.exception("Google カレンダーへの同期に失敗しました（次の回にやり直します）")
            try:
                pull_google_events(db)   # 失敗は gcal_status.pull_error に残す
            except HTTPException as e:
                logger.warning("Google の予定の読み取り: %s", e.detail)


def poll_loop() -> None:
    """30秒後から5分ごと"""
    loops.run_forever(30, POLL_SECONDS, _CalendarPoller(), name="Google 連携")


# ---------- API ----------
@router.post("/api/gcal/sync")
def gcal_sync(db: Session = Depends(get_db)):
    """今すぐGoogleカレンダーへ同期"""
    return push_calendar(db)


@router.post("/api/gcal/pull")
def gcal_pull(db: Session = Depends(get_db)):
    """今すぐGoogleメインカレンダーの予定を読み取る（表示専用）"""
    return pull_google_events(db)


@router.get("/api/gcal/google_events")
def gcal_google_events(start: str, end: str, db: Session = Depends(get_db)):
    """保存済みのGoogle予定（{日付: [予定...]}）。取得時刻も返す"""
    box = crud.get_all_settings(db).get(GOOGLE_PULL_KEY) or {}
    return {"fetched": box.get("fetched") or "", "calendar": box.get("calendar") or "",
            "days": google_events.google_events_between(db, start, end)}


@router.get("/api/phone/timer")
def phone_timer():
    """iPhone で動いているタイマーの状態（約30秒ごとに更新。メモリの値だけで DB は読まない）"""
    return phone_timer_state()


@router.get("/api/gcal/status")
def gcal_status(db: Session = Depends(get_db)):
    ensure_gcal_defaults(db)
    settings = crud.get_all_settings(db)
    return {
        "configured": _credentials(settings) is not None,
        "enabled": bool(settings.get("gcal_enabled")),
        # 保存済みの URL がどれか画面で確認できるように末尾だけ返す（全体は返さない）
        "url_tail": (settings.get("gas_url") or "").strip()[-17:],
        "token_len": len((settings.get("gas_token") or "").strip()),
        "status": settings.get("gcal_status") or {},
    }
