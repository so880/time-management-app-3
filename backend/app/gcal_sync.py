"""Google連携（Apps Script中継）。

仕組み（docs/SETUP_GOOGLE_SYNC.md 参照）：
- ユーザーのGoogleアカウントに貼った Apps Script（gas/gas_bridge.gs）のURLへ
  バックエンドがPOSTし、専用カレンダー「FocusCafe」に予定を書き込む
  → Googleカレンダー公式アプリでスマホからも見られる。
- スマホのページ・iPhoneのショートカットは同じURLへ勉強記録を送り、Apps Script の受け取り箱にためる
  → このモジュールが Apps Script の phone_sync を定期的に呼び、受け取り箱の中身を phone_inbox に渡して
    勉強記録にする（Googleドライブのファイル経由の取り込みは 2026-11 に廃止）。
- Apps Script との通信は http_json（時間切れ付き）。失敗は 502 にして gcal_status に残す
- PC の合言葉の入れ替え（rotate_token。2026-12-03）と、シートの準備の口（sheet_admin）もここから呼ぶ（API は gas_admin_api）

同期対象（今日から28日ぶん）：大学の授業（祝日・振替・休講を反映）／単発予定／
未完了課題の期限（終日イベント）。イベントは説明欄の fcid: タグで管理し、
同期のたびに範囲内を入れ替えるので二重登録されない（入れ替えは Apps Script 側で「作ってから古いものを消す」）。
"""
import hashlib
import json
import logging
import re
import secrets
import string
import threading
import unicodedata
import uuid
from collections import deque
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import clock, crud, http_json, jobs_api, loops, models, phone_inbox, policy, sessions
from .database import SessionLocal, get_db
from .life_assignments import tag_icon
from .life_briefing import briefing
from .life_days import day_info
from .secret_keys import GAS_TOKEN_PENDING_KEY
from .services import google_events, quota, sheet_view

router = APIRouter()
logger = logging.getLogger(__name__)

SYNC_DAYS = 28          # 何日先まで同期するか
POLL_SECONDS = 300      # Google の予定の読み取りの間隔（5分）
AUTO_SYNC_SECONDS = 6 * 3600  # カレンダー自動同期の間隔
GAS_TIMEOUT = 60              # Apps Script の1回の呼び出しの待ち時間の上限（秒）
SHEET_GAS_TIMEOUT = 370       # シートの準備の段階だけ：Apps Script の1回の実行の上限（6分＝360秒）＋余裕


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


def gas_target_if_configured(settings: dict) -> tuple[str, str] | None:
    """Google 連携が有効で URL・合言葉があれば (URL, 合言葉)、なければ None（シートの連携 sheet_sync が使う）"""
    return _credentials(settings) if _configured(settings) else None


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


def _post_gas(url: str, payload: dict, timeout: float = GAS_TIMEOUT) -> dict:
    """Apps Script へ送って返事（dict）を受け取る。失敗は http_json.HttpError（テストではこれを差し替える）"""
    r = http_json.post(url, payload, timeout=timeout)
    if not isinstance(r, dict):
        raise http_json.HttpError("Apps Script の返事の形が違います")
    return r


def call_gas_reply(db: Session, url: str, payload: dict, timeout: float | None = None) -> dict:
    """Apps Script を呼んで返事をそのまま返す（ok でない返事も返す。シートの連携 sheet_sync も使う）。
    つながらない・時間切れは http_json.HttpError。
    合言葉が断られ、入れ替えの途中の新しい値が残っていれば、それで確かめて取り戻し（_recover_token）、1回だけ送り直す。
    取り戻せなければ「合言葉が合っていない」として、裏の呼び出しの間隔を大きく空ける（_note_mismatch）。
    timeout は長く待つ呼び出し（シートの準備）・短く切る呼び出しだけ渡す"""
    r = _post_gas(url, payload) if timeout is None else _post_gas(url, payload, timeout=timeout)
    if not r.get("ok") and _bad_token(r):
        if _recover_token(db):
            return call_gas_reply(db, url, {**payload, "token": crud.get_setting(db, "gas_token")}, timeout)
        _note_mismatch(db, str(payload.get("token") or ""))
    elif r.get("ok") and _MISMATCH["digest"]:
        _clear_mismatch(db)   # 通った（"too many failed attempts" などは合言葉が合ったとは限らないので消さない）
    return r


# 「unknown action」の見分け（2026-12-03 第1段階の申し送り①）：
# - phone_sync は昔からある口なので、これが unknown action なら、アプリに入っている合言葉は PC 用ではない（スマホ用の可能性）
# - phone_sync が通っていれば（版を覚えている）、その口を持たない古い Apps Script
SHEET_MIN_GAS_VERSION = "2026-12-03b"   # シートの連携（第2段階：sheet_app_view・expect_name）に要る Apps Script の版
NOT_PC_TOKEN_TEXT = ("アプリに入っている合言葉が PC 用ではありません（スマホ用の合言葉の可能性があります）。"
                     "Apps Script のスクリプト プロパティ TOKEN_PC の値を入れてください")


def unknown_action_text(settings: dict, action: str, need: str = "") -> str:
    """Apps Script が unknown action と返したときに画面に出す文"""
    st = settings.get("gcal_status") or {}
    version = str(st.get("gas_version") or "")
    if action == "phone_sync" or (not version and st.get("phone_unknown")):
        return NOT_PC_TOKEN_TEXT
    redeploy = "gas/ のファイルを貼り直して、デプロイを管理 → 新バージョンにしてください"
    if version and need:
        return f"Apps Script が古いです（版 {need} 以上が必要・いまは {version}）。{redeploy}"
    if version:
        return f"Apps Script が古いです（いまは版 {version}）。{redeploy}"
    return f"Apps Script が古いです。{redeploy}"


def _call_gas(db: Session, url: str, payload: dict, status_key: str, what: str, timeout: float | None = None) -> dict:
    """Apps Script を呼ぶ（call_gas_reply）。つながらない・失敗の返事は gcal_status[status_key] に残して 502"""
    try:
        r = call_gas_reply(db, url, payload, timeout)
    except http_json.HttpError as e:
        _set_status(db, **{status_key: f"{what}に失敗: {e}"})
        raise HTTPException(status_code=502, detail=f"Apps Scriptへの接続に失敗しました: {e}")
    if not r.get("ok"):
        err = str(r.get("error") or "")
        if err == "unknown action":
            action = str(payload.get("action") or "")
            err = unknown_action_text(crud.get_all_settings(db), action)
            if action == "phone_sync":
                _set_status(db, phone_unknown=True)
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


# ---------- PC の合言葉の入れ替え（2026-12-03。誰も値を見ない） ----------
# 1. 本体が新しい値（英数字 TOKEN_LENGTH 文字。secrets）を作り、送る前に SQLite の gas_token_pending に残す
# 2. Apps Script の token_rotate（今の合言葉で）→ Apps Script は「次の合言葉」として置く（今の値もまだ通る。10分で無効）
# 3. 新しい値で token_confirm → Apps Script が確定（古い値はここで無効）→ 本体が gas_token を新しい値にし、途中の値を消す
# 途中で通信が切れたら：確かめで「Apps Script が新しい値を知っているか」を見る。知っていれば確定、知らなければ途中の値を捨てる
# （古い値のまま）、分からなければ途中の値を残す。確定の返事だけが届かなかったときは、次の呼び出しで古い値が断られた時点で
# _call_gas が途中の値で確かめて取り戻す。どちらの値でも必ずつながる。値は返事・画面・ログに出さない
# 途中の値を捨てるのは、Apps Script の期限（10分）を過ぎてから「知らない」（bad token）を2回見たときだけ。
# 確かめの1回の bad token だけで捨てると、確定が重なった後の1本の返事などで、Apps Script は新しい値なのに本体は古い値に
# 戻ってしまい、取り戻せなくなる（2026-12-03 点検の指摘1）。それまでは新しい入れ替えも始めない（途中の値を上書きしない）
PENDING_DISCARD_SEC = 11 * 60
PENDING_REJECTS_TO_DISCARD = 2
TOKEN_ALPHABET = string.ascii_letters + string.digits
TOKEN_LENGTH = 64
TOKEN_PENDING_KEY = GAS_TOKEN_PENDING_KEY
TOKEN_ROTATED_KEY = "gas_token_rotated"   # 最後に入れ替えた日時（"YYYY-MM-DD HH:MM"。gate_api.PROTECTED_SETTING_KEYS）
OLD_GAS_DETAIL = ("Apps Script が古いので入れ替えられません（gas/gas_bridge.gs を貼り直し、"
                  "デプロイを管理 → 新バージョンにしてください）")
_ROTATE_LOCK = threading.Lock()   # 入れ替えは1本ずつ（二度押し・裏の取り戻しと重ならない）


def new_gas_token() -> str:
    """新しい合言葉（英数字だけ。secrets の公式の作り方）"""
    return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))


def _bad_token(r: dict) -> bool:
    return str(r.get("error") or "").startswith("bad token")


def _pending_token(settings: dict) -> str:
    p = settings.get(TOKEN_PENDING_KEY)
    return str(p.get("value") or "") if isinstance(p, dict) else ""


def _confirm(url: str, value: str) -> str:
    """value で token_confirm を呼ぶ。confirmed（Apps Script の TOKEN_PC は value）／rejected（Apps Script は value を知らない）／
    unknown（つながらない・ほかのエラー）"""
    try:
        r = _post_gas(url, {"token": value, "action": "token_confirm"})
    except http_json.HttpError:
        return "unknown"
    if r.get("ok") and r.get("confirmed"):
        return "confirmed"
    return "rejected" if _bad_token(r) else "unknown"


def _resolve_pending(db: Session) -> str:
    """入れ替えの途中の値を片づける（ロックは呼び出し側）。none（途中の値が無い）／confirmed（新しい値にした）／
    rejected（Apps Script は知らないと言った。途中の値はまだ残す）／discarded（期限の後に2回知らないと言ったので捨てた。
    古い値のまま）／unknown（分からない。途中の値を残す）"""
    settings = crud.get_all_settings(db)
    value = _pending_token(settings)
    if not value:
        return "none"
    url = (settings.get("gas_url") or "").strip()
    result = _confirm(url, value) if url else "unknown"
    if result == "confirmed":
        crud.set_setting(db, "gas_token", value)
        crud.set_setting(db, TOKEN_PENDING_KEY, None)
        crud.set_setting(db, TOKEN_ROTATED_KEY, clock.now().strftime("%Y-%m-%d %H:%M"))
        _set_status(db, token_error=None)   # 一緒に commit
        logger.info("Apps Script の PC の合言葉を新しくしました")
    elif result == "rejected":
        p = dict(settings.get(TOKEN_PENDING_KEY) or {})
        p["rejects"] = int(p.get("rejects") or 0) + 1
        try:
            age = clock.timestamp() - float(p.get("ts") or 0)
        except (TypeError, ValueError):
            age = PENDING_DISCARD_SEC   # 古い形（ts なし）：期限を過ぎたものとみなす
        if p["rejects"] >= PENDING_REJECTS_TO_DISCARD and age >= PENDING_DISCARD_SEC:
            crud.set_setting(db, TOKEN_PENDING_KEY, None)
            result = "discarded"
        else:
            crud.set_setting(db, TOKEN_PENDING_KEY, p)
        db.commit()
    return result


def _recover_token(db: Session) -> bool:
    """古い値が断られたときの取り戻し。途中の値で確定できたら True（入れ替えの最中なら何もしない）"""
    if not _pending_token(crud.get_all_settings(db)) or not _ROTATE_LOCK.acquire(blocking=False):
        return False
    try:
        return _resolve_pending(db) == "confirmed"
    finally:
        _ROTATE_LOCK.release()


# ---------- 合言葉が合っていないとき（2026-12-03 点検の指摘1） ----------
# 取り戻せない bad token のあとも裏の呼び出し（スマホの確認 5〜30秒ごと・予定の読み取り 5分ごと）を続けると、
# Apps Script の「違う合言葉は1時間に20回まで」に当たり、スマホ（TOKEN_PHONE）まで1時間締め出される。
# そこで、同じ合言葉のまま断られたら、裏の呼び出しを TOKEN_MISMATCH_BACKOFF_SEC 空け、画面に TOKEN_MISMATCH_TEXT を出す。
# 本人が合言葉を入れ直したら（値が変わったら）すぐ再開。どれかの呼び出しが通れば消す。記録はメモリだけ（値は持たず、ハッシュだけ）
TOKEN_MISMATCH_TEXT = "Google 連携の合言葉が合っていません。Apps Script の TOKEN_PC を入れ直してください"
TOKEN_MISMATCH_BACKOFF_SEC = 30 * 60
_MISMATCH = {"until": 0.0, "digest": ""}


def reset_token_mismatch() -> None:
    """本体の起動直後と同じにする（テスト用）"""
    _MISMATCH.update(until=0.0, digest="")


def _digest(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def _note_mismatch(db: Session, token: str) -> None:
    _MISMATCH.update(until=clock.timestamp() + TOKEN_MISMATCH_BACKOFF_SEC, digest=_digest(token))
    _set_status(db, token_mismatch=TOKEN_MISMATCH_TEXT)
    logger.warning("Apps Script に合言葉を断られました（%d 分あけて試します）", TOKEN_MISMATCH_BACKOFF_SEC // 60)


def _clear_mismatch(db: Session) -> None:
    reset_token_mismatch()
    _set_status(db, token_mismatch=None)


def token_backoff_active(settings: dict) -> bool:
    """いまの合言葉が断られたばかりで、裏の呼び出しを休む間か（本人が押した操作は休まない）"""
    if not _MISMATCH["digest"] or clock.timestamp() >= _MISMATCH["until"]:
        return False
    return _MISMATCH["digest"] == _digest(str(settings.get("gas_token") or ""))


def _rotated_reply(db: Session) -> dict:
    at = str(crud.get_setting(db, TOKEN_ROTATED_KEY) or "")
    try:
        _d, hm = at.split(" ")
        y, mo, d = _d.split("-")
        h, mi = hm.split(":")
        text = f"新しくしました（{int(mo)}月{int(d)}日 {int(h)}時{mi}分）"
    except ValueError:
        text = "新しくしました"
    return {"ok": True, "rotated_at": at, "message": text}


def rotate_token(db: Session) -> dict:
    """PC の合言葉を新しくする（gas_admin_api が、PC の中から・制限中でないことを確かめてから呼ぶ）。
    返事に値は入れない。二度押し（入れ替えの最中）は 409"""
    if not _ROTATE_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="合言葉を入れ替えている途中です。終わるまでお待ちください")
    try:
        return _rotate_locked(db)
    finally:
        _ROTATE_LOCK.release()


def _rotate_locked(db: Session) -> dict:
    ensure_gcal_defaults(db)
    _gas_target(crud.get_all_settings(db))   # URL・合言葉が無ければ 400
    prev = _resolve_pending(db)   # 前の入れ替えの途中が残っていれば、先に片づける
    if prev == "unknown":
        raise HTTPException(status_code=502, detail="前の入れ替えの結果を Apps Script に確かめられませんでした。"
                                                    "通信を確かめて、もう一度押してください（今の合言葉のまま使えます）")
    if prev == "confirmed":
        return _rotated_reply(db)
    if prev == "rejected":
        raise HTTPException(status_code=409, detail="前の入れ替えの片づけを待っています。今の合言葉のまま使えます。"
                                                    "10分ほどたってから、もう一度押してください")
    url, old = _gas_target(crud.get_all_settings(db))
    new = new_gas_token()
    crud.set_setting(db, TOKEN_PENDING_KEY, {"value": new, "at": clock.now().strftime("%Y-%m-%d %H:%M:%S"),
                                             "ts": clock.timestamp(), "rejects": 0})
    db.commit()   # 送る前に残す（送った後に本体が止まっても、新しい値を失わない）
    try:
        r = _post_gas(url, {"token": old, "action": "token_rotate", "new_token": new})
    except http_json.HttpError:
        r = None   # 届いたかどうか分からない：次の確かめで分かる
    if r is not None and not r.get("ok"):
        crud.set_setting(db, TOKEN_PENDING_KEY, None)
        db.commit()
        err = str(r.get("error") or "")
        detail = OLD_GAS_DETAIL if err == "unknown action" else f"Apps Script側エラー: {err}（合言葉は今までのままです）"
        _set_status(db, token_error=detail)
        raise HTTPException(status_code=502, detail=detail)
    result = _resolve_pending(db)
    if result == "confirmed":
        return _rotated_reply(db)
    if result in ("rejected", "discarded"):
        detail = "Apps Script に届きませんでした。合言葉は今までのままです（10分ほどたってから、もう一度押してください）"
    else:
        detail = ("新しい合言葉を確かめられませんでした。今の合言葉か新しい合言葉のどちらかで、自動でつながります。"
                  "通信を確かめて、もう一度押してください")
    _set_status(db, token_error=detail)
    raise HTTPException(status_code=502, detail=detail)


# ---------- シートの準備（第3部）を PC の合言葉の口で行う（2026-12-03。tools/sheet_setup_run.py が使う） ----------
# 段階 → Apps Script の口。check と status は同じ口（status はツールが短いまとめだけを出す）
SHEET_STEPS = {
    "prepare": "sheet_prepare_tabs",
    "check": "sheet_self_check",
    "status": "sheet_self_check",
    "import-preview": "sheet_import_preview",
    "import-confirm": "sheet_import_confirm",
    "match-preview": "sheet_match_preview",
    "match-confirm": "sheet_match_confirm",
    "triggers": "sheet_triggers_install",
    "triggers-remove": "sheet_triggers_remove",
    "resume": "sheet_sync_resume",
    "sheet-id": "sheet_id_set",
}
SHEET_ID_RE = re.compile(r"[A-Za-z0-9_-]{25,100}")
_SHEET_URL_RE = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]+)")


def clean_sheet_id(raw: str) -> str:
    """シートの ID（URL を貼られたら /d/ と / の間）。形が違えば 422"""
    text = str(raw or "").strip()
    m = _SHEET_URL_RE.search(text)
    sid = m.group(1) if m else text
    if not SHEET_ID_RE.fullmatch(sid):
        raise HTTPException(status_code=422, detail="シートの ID の形が違います（アドレスの /d/ と /edit の間の文字）")
    return sid


def sheet_admin(db: Session, step: str, sheet_id: str = "") -> dict:
    """シートの準備の段階を1つ行う。合言葉は本体の設定のものを本体の中で使う（返事に入れない）"""
    action = SHEET_STEPS.get(step)
    if action is None:
        raise HTTPException(status_code=404, detail="その段階はありません：" + "・".join(SHEET_STEPS))
    payload = {"action": action, "req_id": uuid.uuid4().hex}
    if step == "sheet-id":
        payload["sheet_id"] = clean_sheet_id(sheet_id)
    ensure_gcal_defaults(db)
    url, token = _gas_target(crud.get_all_settings(db))
    r = _call_gas(db, url, {"token": token, **payload}, "sheet_error", "シートの準備", timeout=SHEET_GAS_TIMEOUT)
    _set_status(db, sheet_error=None)
    return {k: v for k, v in r.items() if k != "token"}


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
        # シートの写しが作った予定の印（行の ID。T…・E…。Apps Script 2026-11-30 以降。古い版・印の無い予定は ""）
        "sheetId": clean_sheet_tag(raw.get("sheetId")),
    }


SHEET_TAG_RE = re.compile(r"[TE][0-9]{1,8}")
SHEET_TAG_ODD = "?"   # 印はあるが形が違う（人が ID を書き換えた・桁が多いなど）


def clean_sheet_tag(raw) -> str:
    """予定の印（シートの行の ID）を T012・E001 の形にそろえる（全角・小文字・前後の空白も）。
    印が無い（古い Apps Script・人が作った予定）ときだけ ""。印があって形が違えば SHEET_TAG_ODD
    （2026-12-03 点検 1：形が違っても「シートの予定」として特例にしない。カメラを止めない T… は形の正しいものだけ）"""
    if raw is None or raw is False:
        return ""
    raw_text = str(raw)
    if raw_text == "":
        return ""
    text = unicodedata.normalize("NFKC", raw_text).strip().upper()
    return text if SHEET_TAG_RE.fullmatch(text) else SHEET_TAG_ODD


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
                                  recurring=ev["recurring"], owned_by_me=ev["ownedByMe"], sheet_id=ev["sheetId"]))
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
        google, sheet = sheet_view.calendar_for(db, d)   # シートから写した Google の予定は除く（2026-12-03）
        for ev in google:
            events.append({"date": d, "start": ev.get("start") or "", "end": ev.get("end") or "",
                           "title": ev.get("title") or "", "google": True, "done": False})
        for ev in sheet:
            if ev["kind"] == "event":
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


# ---------- iPhone のタイマーと受け取り箱（Apps Script に直接問い合わせ） ----------
# 間隔（2026-12-01 見直し。目標：スマホ → PC・PC → スマホのどちらも、ふつう10秒以内）：
# - 新しい Apps Script（返事に proto=2）：PC かスマホが計測中・止めた結果を待つ間は5秒、それ以外は10秒ごと。
#   PC の計測の様子が変わったら（開始・停止・項目選び待ち）、間隔を待たずに送る（1秒ごとに見る）
# - 古い Apps Script（proto なし）：以前と同じ30秒（古い版は1回の呼び出しでプロパティを10回ほど読み書きするため）
# - Apps Script の1日の上限（公式：個人のアカウントはプロパティの読み書き 50,000 回/日）に収まるよう、新しい版は
#   1回の phone_sync で getProperties を2回だけ使う。選択肢は中身が変わったとき・5分ごとだけ送る
PHONE_POLL_SECONDS = 30            # 古い Apps Script のときの間隔（以前と同じ）
PHONE_POLL_IDLE_SECONDS = 10       # 新しい Apps Script：どこも計測していないとき
PHONE_POLL_FAST_SECONDS = 5        # 新しい Apps Script：計測中・止めた結果を待つ間
PHONE_TICK_SECONDS = 1             # PC の様子が変わったかを見る間隔
PHONE_MIN_GAP_SECONDS = 2          # 続けて呼ぶときの最短の間
PHONE_FAIL_BACKOFF_SECONDS = 30    # 通信できない・Apps Script がエラーのあとは、これだけ待つ
PHONE_PROTO = 2                    # phone_sync の取り決めの版（gas_bridge.gs の PHONE_SYNC_PROTO）
CHOICES_RESEND_SECONDS = 300       # 選択肢が変わらなくても送り直す間隔
STOP_RESULT_WAIT_SECONDS = 30      # 止めてから記録・保留が見えるまで待つ長さ（過ぎたら「記録なし」「数えない」）
STOP_RESULT_KEEP_SECONDS = 1800    # 止めた結果をスマホに見せ続ける長さ
CMD_LATE_TOLERANCE_MS = 5000       # 合図を頼んだ時刻と計測を始めた時刻の比べ方の余裕（時計の小さなずれ）
_DONE_IDS_KEEP = 20

_PHONE_TIMER = {"running": False, "task": "", "started_ms": 0}
# phone_sync の受け渡しの記録（メモリだけ）：proto＝Apps Script の版（0＝古い・まだ分からない）、ack＝最後に実行した合図の番号、
# ack_sent＝その番号を Apps Script に返したか、done_ids＝実行した合図の番号（同じ番号を2回実行しない）、
# last_stop＝最後にスマホの合図で止めた計測（結果をスマホに見せる）、choices_key/at＝最後に送った選択肢
_SYNC: dict = {}
_SYNC_LOCK = threading.Lock()


def reset_phone_sync() -> None:
    """受け渡しの記録を空にする（本体の起動直後と同じ。テスト用）"""
    _SYNC.clear()
    _SYNC.update(proto=0, ack="", ack_sent=True, done_ids=deque(maxlen=_DONE_IDS_KEEP), last_stop=None,
                 choices_key="", choices_at=0.0)


reset_phone_sync()


def phone_timer_state() -> dict:
    """iPhone で動いているタイマー（アプリの表示用）。elapsed は PC 側の時計で補正"""
    if not _PHONE_TIMER["running"]:
        return {"running": False, "task": "", "elapsed_sec": 0}
    elapsed = int(clock.timestamp() - _PHONE_TIMER["started_ms"] / 1000)
    started_at = _PHONE_TIMER["started_ms"] / 1000 if _PHONE_TIMER["started_ms"] else None   # 始めた時刻（UNIX 秒）
    return {"running": True, "task": _PHONE_TIMER["task"], "elapsed_sec": max(0, elapsed), "started_at": started_at}


def _phone_only(t: dict, pc: dict) -> dict:
    """Apps Script の返事の timer のうち、iPhone のタイマーだけを残す（PC の計測なら {}）。
    Apps Script の timerState は、スマホのタイマーが無ければスマホ用ページの表示のために PC の計測（いま送った pc_timer）を
    source 'pc' で返す。それを iPhone のタイマーとして覚えると、小窓を止めたあとも次の確認（最長30秒）まで
    アプリのホームの数字が「📱 …」として動き続け、PC の習慣の計測を「スマホから始めた」と断った記録も残っていた
    （2026-11-27 に確認）。source の無い古い Apps Script では、始めた時刻が送った PC の計測と同じなら PC のものとみなす"""
    if not t.get("running"):
        return t
    if t.get("source") == "pc":
        return {}
    try:
        same = bool(pc.get("running")) and int(t.get("started") or 0) == int(pc.get("started") or 0) != 0
    except (TypeError, ValueError):
        same = False
    return {} if same else t


def _stop_waiting(now: float | None = None) -> bool:
    """スマホの合図で止めた結果を、まだスマホに知らせている途中か（その間は短い間隔で送る）"""
    ls = _SYNC.get("last_stop")
    now = clock.timestamp() if now is None else now
    return bool(ls) and now - ls["at"] < STOP_RESULT_WAIT_SECONDS * 2


def phone_interval(pc: dict) -> int:
    """次に phone_sync を呼ぶまでの間隔（秒）。上の決まりのとおり"""
    if int(_SYNC.get("proto") or 0) < PHONE_PROTO:
        return PHONE_POLL_SECONDS
    if pc.get("running") or _PHONE_TIMER["running"] or _stop_waiting():
        return PHONE_POLL_FAST_SECONDS
    return PHONE_POLL_IDLE_SECONDS


def _stop_result(db: Session, pc: dict) -> dict | None:
    """スマホの合図で止めた計測の結果（スマホのページに見せる）。state：
    none＝PC は計測していなかった／waiting＝止めている途中／awaiting＝PC の小窓で項目を選ぶまで記録されない／
    recorded＝記録した（minutes＝計測した分・credited＝数えた分）／no_record＝記録が無い（1分未満など）／
    pending_auto＝自動の計測の保留ができた（PC で答えるまで数えない）／auto_dropped＝自動の計測は短くて保留にしなかった"""
    ls = _SYNC.get("last_stop")
    if not ls:
        return None
    age = clock.timestamp() - ls["at"]
    if age > STOP_RESULT_KEEP_SECONDS:
        _SYNC["last_stop"] = None
        return None
    out = {"cmd_id": ls["cmd_id"], "state": "waiting", "task": ls["task"], "minutes": 0, "credited": 0}
    if not ls["kind"] and ls.get("stopped_by"):
        # 合図が届く前に、本体が止めていた（席を離れた等）：その知らせと記録の数を出す（記録は1回だけ）
        sb = ls["stopped_by"]
        c = sb.get("counted") or {}
        out.update(state="already", task=sb.get("task") or "", reason=sb.get("reason") or "", at_hm=sb.get("at_hm") or "",
                   minutes=int(c.get("measured_min") or 0), credited=int(c.get("credited_min") or 0))
    elif not ls["kind"]:
        out.update(state="none", task="")
    elif ls["auto"]:
        if int(pc.get("auto_pending") or 0) > ls["auto_pending"]:
            out["state"] = "pending_auto"
        elif age >= STOP_RESULT_WAIT_SECONDS and not pc.get("running"):
            out["state"] = "auto_dropped"
    elif pc.get("awaiting"):
        out["state"] = "awaiting"
    else:
        # 止めた後に書いた PC のタイマーの記録（番号つきで覚えたもの）の数をそのまま使う：小窓・ふりかえりの
        # 「計測 ○分のうち数えた ○分・内訳」（services/counting.summary）と同じ数。同じ時間の別の記録は混ぜない
        recs = [r for r in sessions.records_after(ls.get("base_seq", 0))
                if r["source"] == ls["kind"] and isinstance(r.get("counted"), dict) and r["counted"]]
        if recs:
            c = recs[0]["counted"]
            out.update(state="recorded", minutes=int(c.get("measured_min") or 0),
                       credited=int(c.get("credited_min") or 0), detail=_uncounted_text(c))
        else:
            n, minutes, credited = sessions.recorded_since(db, ls["base_id"])   # 番号を覚える前の本体・テストの道
            if n:
                out.update(state="recorded", minutes=minutes, credited=credited)
            elif age >= STOP_RESULT_WAIT_SECONDS and not pc.get("running"):
                out["state"] = "no_record"
    return out


def _uncounted_text(c: dict) -> str:
    """「数えなかった内訳：カメラ停止 129分・席にいない 70分」（数えなかった分が無ければ空）"""
    items = c.get("uncounted") or []
    if not items:
        return ""
    return "数えなかった内訳：" + "・".join(f"{x.get('label')} {x.get('minutes')}分" for x in items)


def _late_command(cmd_at, pc: dict) -> bool:
    """合図を頼んだ時刻より後に始めた計測か（その合図では止めない）。分からなければ False（止める）"""
    try:
        at = int(cmd_at or 0)
        started = int(pc.get("started") or 0)
    except (TypeError, ValueError):
        return False
    return bool(at) and bool(pc.get("running")) and started > at + CMD_LATE_TOLERANCE_MS


def _run_stop_command(db: Session, r: dict, pc: dict, pc_stop) -> None:
    """スマホからの「PC の計測を止めて記録」を実行する。番号（cmd_id）があれば、同じ番号は2回実行せず、
    次の phone_sync で受け取り（cmd_ack）を返す。番号の無い古い Apps Script の合図は届いた1回だけ実行する"""
    cid = str(r.get("cmd_id") or "")
    if cid and cid in _SYNC["done_ids"]:
        _SYNC.update(ack=cid, ack_sent=False)   # 前の受け取りの返事が届かなかった：もう一度返す
        return
    kind = ""
    base = sessions.latest_log_id(db)
    base_seq = sessions.record_seq()
    if cid and _late_command(r.get("cmd_at"), pc):
        logger.info("スマホからの停止の合図より後に始めた計測なので、止めません（受け取りだけ返します）")
    else:
        try:
            kind = str(pc_stop() or "")
        except Exception:
            logger.exception("スマホからの「PC の計測を止める」を実行できませんでした")
            return   # 受け取りを返さない（Apps Script は期限まで合図を残すので、次の回にやり直す）
    task = str(pc.get("task") or "") if pc.get("running") else ""
    _SYNC["last_stop"] = {"cmd_id": cid, "kind": kind, "auto": bool(pc.get("auto")), "task": task, "base_id": base,
                          "base_seq": base_seq, "auto_pending": int(pc.get("auto_pending") or 0), "at": clock.timestamp(),
                          "stopped_by": pc.get("stopped_by") if not kind else None}
    if cid:
        _SYNC["done_ids"].append(cid)
        _SYNC.update(ack=cid, ack_sent=False)


def _choices_to_send(db: Session) -> dict | None:
    """送る選択肢。新しい Apps Script には中身が変わったとき・CHOICES_RESEND_SECONDS ごとだけ（古い版には毎回）"""
    try:
        choices = build_phone_choices(db)
    except Exception:
        logger.exception("スマホ用ページの選択肢を作れません（今回は送りません）")
        db.rollback()
        return None
    key = json.dumps({k: v for k, v in choices.items() if k != "updated"}, ensure_ascii=False, sort_keys=True)
    fresh = clock.timestamp() - _SYNC["choices_at"] < CHOICES_RESEND_SECONDS
    if int(_SYNC.get("proto") or 0) >= PHONE_PROTO and key == _SYNC["choices_key"] and fresh:
        return None
    _SYNC["pending_choices_key"] = key
    return choices


def phone_sync_once(db: Session, pc_timer=None, pc_stop=None) -> dict:
    """Apps Script の phone_sync を1回呼び、タイマー状態の更新と受け取り箱の取り込みを行う。
    pc_timer：PC 側の計測状態を返す関数（スマホ用ページに見せる）、pc_stop：スマホからの「PC の計測を止めて記録」を
    実行する関数（どちらも widget_api のもの。呼ぶ側が渡す）。つながらない・失敗の返事は 502。
    裏のループと画面の「今すぐ取り込む」が同時に呼んでも、受け渡しの記録（_SYNC）が混ざらないよう1本ずつ"""
    with _SYNC_LOCK:
        return _phone_sync_locked(db, pc_timer, pc_stop)


def _phone_sync_locked(db: Session, pc_timer, pc_stop) -> dict:
    settings = crud.get_all_settings(db)
    url, token = _gas_target(settings, GAS_MISSING)
    pc = {"running": False}
    if pc_timer is not None:
        try:
            pc = pc_timer()
        except Exception:
            logger.exception("PC の計測状態を読めません（スマホには「計測なし」と見せます）")
    report = dict(pc)
    result = _stop_result(db, pc)
    if result is not None:
        report["last_stop"] = result
    payload = {"token": token, "action": "phone_sync", "pc_timer": report, "proto": PHONE_PROTO,
               "cmd_ack": _SYNC["ack"], "inbox_after": float(settings.get(phone_inbox.LAST_KEY) or 0)}
    # スマホ用ページの選択肢・予定・課題も一緒に送る（スマホのページがいつ開かれても最新になるように）
    choices = _choices_to_send(db)
    if choices is not None:
        payload["choices"] = choices
    r = _call_gas(db, url, payload, "phone_error", "iPhone の記録の確認")
    _note_gas_version(db, settings, r)
    try:
        _SYNC["proto"] = int(r.get("proto") or 0)
    except (TypeError, ValueError):
        _SYNC["proto"] = 0
    if payload["cmd_ack"]:
        _SYNC["ack_sent"] = True
    if choices is not None and _SYNC.get("pending_choices_key"):
        _SYNC.update(choices_key=_SYNC.pop("pending_choices_key"), choices_at=clock.timestamp())
    # スマホから「PC の計測を止めて記録」が来ていたら実行
    if r.get("cmd") == "pc_stop" and pc_stop is not None:
        _run_stop_command(db, r, pc, pc_stop)
    t = _phone_only(r.get("timer") or {}, pc)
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


def _note_gas_version(db: Session, settings: dict, r: dict) -> None:
    """phone_sync の返事の Apps Script の版を gcal_status.gas_version に残す（変わったときだけ書く。
    「Apps Script が古い」の文と、設定画面の版の表示に使う）。通ったので phone_unknown（PC 用でない合言葉の印）は消す"""
    version = str(r.get("version") or "")[:40]
    st = settings.get("gcal_status") or {}
    if version and (st.get("gas_version") != version or st.get("phone_unknown")):
        _set_status(db, gas_version=version, phone_unknown=None)


def phone_poll_once(pc_timer=None, pc_stop=None) -> bool:
    """iPhone のスタート/ストップ・受け取り箱を1回確認する（失敗は gcal_status.phone_error に残す）。
    通信できた（または Google 連携が無効で何もしなかった）ら True、失敗なら False"""
    with SessionLocal() as db:
        settings = crud.get_all_settings(db)
        if not _configured(settings) or token_backoff_active(settings):
            return True   # 合言葉が合っていない間は休む（画面に gcal_status.token_mismatch を出している）
        try:
            phone_sync_once(db, pc_timer, pc_stop)
        except HTTPException as e:
            db.rollback()
            _set_status(db, phone_error=str(e.detail))
            return False
        except Exception as e:   # 取り込み中の想定外エラーも画面で見えるようにする
            db.rollback()
            _set_status(db, phone_error=f"取り込みエラー: {type(e).__name__}: {str(e)[:160]}")
            raise   # PhonePoller が待ちを入れ、loops.run_forever が記録する
        if (crud.get_setting(db, "gcal_status") or {}).get("phone_error"):
            _set_status(db, phone_error=None)
        return True


def _pc_key(pc: dict) -> tuple:
    """スマホに知らせたい PC の様子（変わったら間隔を待たずに送る）"""
    return (bool(pc.get("running")), str(pc.get("task") or ""), pc.get("started"), bool(pc.get("awaiting")),
            int(pc.get("auto_pending") or 0))


class PhonePoller:
    """PHONE_TICK_SECONDS ごとに呼ばれ、phone_sync を呼ぶ時かを決める：
    受け取りをまだ返していない合図がある・PC の様子が変わった・間隔（phone_interval）が過ぎた。
    失敗のあとは PHONE_FAIL_BACKOFF_SECONDS 待つ。続けて呼ぶ間は PHONE_MIN_GAP_SECONDS 以上あける"""

    def __init__(self, pc_timer=None, pc_stop=None):
        self.pc_timer = pc_timer
        self.pc_stop = pc_stop
        self.last_call = 0.0
        self.last_key = None
        self.wait_until = 0.0

    def _pc(self) -> dict:
        if self.pc_timer is None:
            return {"running": False}
        try:
            return self.pc_timer()
        except Exception:
            logger.exception("PC の計測状態を読めません")
            return {"running": False}

    def due(self, now: float, key: tuple, pc: dict) -> bool:
        if now < self.wait_until or now - self.last_call < PHONE_MIN_GAP_SECONDS:
            return False
        if _SYNC["ack"] and not _SYNC["ack_sent"]:
            return True
        return key != self.last_key or now - self.last_call >= phone_interval(pc)

    def __call__(self) -> None:
        now = clock.timestamp()
        pc = self._pc()
        key = _pc_key(pc)
        if not self.due(now, key, pc):
            return
        self.last_call, self.last_key = now, key
        ok = False
        try:
            ok = phone_poll_once(self.pc_timer, self.pc_stop)
        finally:
            if not ok:
                self.wait_until = now + PHONE_FAIL_BACKOFF_SECONDS


def phone_poll_loop(pc_timer=None, pc_stop=None) -> None:
    """iPhone のスタート/ストップを早く反映するためのループ（20秒後から。間隔は PhonePoller が決める）"""
    loops.run_forever(20, PHONE_TICK_SECONDS, PhonePoller(pc_timer, pc_stop), name="iPhone の確認")


# ---------- バックグラウンド（カレンダー自動同期＋メインカレンダーの読み取り） ----------
class _CalendarPoller:
    """5分ごとに呼ばれる。6時間ごとに FocusCafe カレンダーへ送り、毎回メインカレンダーを読む。
    送るのと読むのは別々に失敗を扱う（片方の失敗でもう片方を止めない）"""

    def __init__(self):
        self.last_push = 0.0

    def __call__(self) -> None:
        with SessionLocal() as db:
            ensure_gcal_defaults(db)
            settings = crud.get_all_settings(db)
            if not _configured(settings) or token_backoff_active(settings):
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
        # 合言葉を最後に入れ替えた日時・入れ替えの途中か（値は返さない）
        "token_rotated": str(settings.get(TOKEN_ROTATED_KEY) or ""),
        "token_pending": bool(_pending_token(settings)),
        "status": settings.get("gcal_status") or {},
    }
