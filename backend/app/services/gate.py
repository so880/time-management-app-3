"""解放判定（ゲーム・サイト制限を外してよいか）と、ワーカーが読む settings["gate_today"] の書き込み。

- gate_state … 判定の本体（読むだけ）。やることは quota、特例は exemptions と google_events から
- publish_gate … 判定して gate_today を書く（commit は呼び出し側）
- unlock_request_dicts … 緊急解除の申請の記録（unlock_requests）
"""
import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock, crud, logic, models, policy
from . import exemptions, google_events, quota

logger = logging.getLogger(__name__)

REFRESH_SEC = 60   # gate_today を書き直す間隔（policy.GATE_STALE_SEC＝180 より十分短く）


def ensure_gate_defaults(db: Session) -> None:
    """設定の初期化（欠けているキーだけ既定値を入れる。起動時に1回。commit は呼び出し側）"""
    crud.ensure_defaults(db, (
        ("site_block_enabled", True),
        ("site_block_list", list(policy.SITE_DEFAULT_KEYWORDS)),
        ("keyboard_weekly", ""),
    ))


def _calendar_exemptions(db: Session, day: str) -> list[dict]:
    """Googleカレンダー（読み取り済み）の面接などの予定による特例 [{title, start, end}]（前後の余白込み）"""
    out = []
    cal_minutes = 0   # カレンダーの予定による特例の、その日の合計（前後の余白を除く）
    events = sorted(google_events.google_events_for(db, day),
                    key=lambda e: policy.norm_hm(e.get("start")) or "99:99")   # 開始の早い順（"9:00" も正しく並べる）
    for ev in events:
        title = str(ev.get("title") or "")
        if not policy.is_exempt_kind(title) or ev.get("allday"):
            continue
        # シート（スマホ・チャットの Claude も書き換えられる）から写した予定（印つき）は特例にしない
        # （2026-12-03 依頼者の決定 3。シートの書き換えから制限の解除につながる道をなくす。外れる時間は増えない）
        if ev.get("sheetId"):
            continue
        # 繰り返しの予定（1回作れば毎日解除になる）と、他人からの招待は対象外。
        # 分からないもの（Apps Script が古い・列の追加前のデータ）も対象外（2026-11-07 依頼者の承認）
        if ev.get("recurring") is not False or ev.get("ownedByMe") is not True:
            continue
        start, end = policy.norm_hm(ev.get("start")), policy.norm_hm(ev.get("end"))
        if not start or not end or end <= start:
            continue   # 日をまたぐ・不正な時刻は対象外（夜通しの時間帯と読まれないように）
        # 抜け道防止：開始の24時間以上前に作成された予定だけ（作成日時が無い古いデータは対象外）
        if not policy.lead_ok(ev.get("created"), datetime.strptime(f"{day} {start}", "%Y-%m-%d %H:%M")):
            continue
        # 1件の長さの上限（AI 審査の申請と同じ。2026-11-06 依頼者の承認）。長すぎる予定は特例にしない。
        # 週の件数の上限は付けない（面接が週3件を超えても対応できるように。依頼者の指示）
        length = policy.span_minutes(start, end)
        if length > policy.EXEMPT_MAX_MINUTES:
            continue
        # 1日の合計の上限（予定を並べて1日中解除にできないように。2026-11-06 依頼者の承認）。開始の早い順に数える
        if cal_minutes + length > policy.EXEMPT_CALENDAR_DAY_MAX_MINUTES:
            continue
        cal_minutes += length
        # 前後の余白はその日の中で止める（00:00 より前・23:59 より後に回り込ませない）
        out.append({"title": title,
                    "start": policy.shift_clamped(day, start, -policy.EXEMPT_MARGIN_MIN),
                    "end": policy.shift_clamped(day, end, policy.EXEMPT_MARGIN_MIN)})
    return out


def exemption_windows(db: Session, day: str) -> list[dict]:
    """その日の特例時間帯の一覧 [{title, start, end}]（読むだけ。DB・ファイルに書かない）。
    (1) Claude が審査して承認した申請（exemption_api。24時間以上前に申請・週3件・1件3時間まで）
    (2) Googleカレンダー（読み取り済み）の面接などの予定（24時間以上前に作成）
    どちらかが読めない（決定ファイルが壊れている・連携の失敗など）ときは、その分を「特例なし」にする
    （制限は外れない方向）。原因を追えるようにログに残す"""
    out = []
    for label, source in (("AI 審査の申請", exemptions.approved_windows),
                          ("Google カレンダーの予定", _calendar_exemptions)):
        try:
            out.extend(source(db, day))
        except Exception:
            logger.exception("特例（%s）を読めませんでした。この分は特例なしとして扱います", label)
    return out


def current_exemption(db: Session, now: datetime | None = None, windows: list[dict] | None = None) -> dict | None:
    """いま特例中ならその予定、違えば None（windows を渡せば計算し直さない）"""
    now = now or clock.now()
    hm = now.strftime("%H:%M")
    if windows is None:
        windows = exemption_windows(db, now.date().isoformat())
    for w in windows:
        if policy.in_window(hm, w["start"], w["end"]):
            return w
    return None


_SNAPSHOT_KEYS = ("date", "tasks_done", "game_unlocked", "site_unlocked", "game_lock_at", "site_lock_at")


def gate_state(db: Session, now: datetime | None = None) -> dict:
    """解放判定の本体（読むだけ。DB に書かない）。now は1回の判定で1つだけ使う（0時をまたいでずれないように）。

    やること（必須・習慣）は quota.todo_today（→ quota_status）から読む。
    戻り値は画面に返す形（/api/gate/status）。ワーカー用の形は "snapshot"。"""
    now = now or clock.now()
    t = now.date().isoformat()
    settings = crud.get_all_settings(db)
    td = quota.todo_today(db, now=now, settings=settings)
    tasks_done = td["tasks_done"]

    # 🎮 ゲーム：基本条件（勉強時間≥目標・ゲームができる時間帯・今日のデータ）＋ ノルマ完了
    # 時間帯は policy.GAME_WINDOW に固定。設定値は使わない（変更＝抜け道になるため）
    st = crud.state_view(db, now)
    study = crud.study_minutes(db, t)
    goal_met = logic.study_goal_met(st["target_date"], study, st["target_value"], now)
    window_open = logic.is_unlock_time(now)
    game_base = goal_met and window_open
    # 🛑 承認された解除：今日の、申請した時間帯の中だけ有効（ワーカーと同じ判定）
    eu = settings.get("emergency_unlock_day") or {}
    eu_game = policy.unlock_window_active(eu, "game", now)
    eu_site = policy.unlock_window_active(eu, "site", now)
    # 💼 面接などの予定の時間帯は、すべての制限を外す（前後 policy.EXEMPT_MARGIN_MIN 分を含む）。1回だけ計算する
    windows = exemption_windows(db, t)
    exempt = current_exemption(db, now, windows)

    # PC のタイムゾーンが日本時間でないときは解放しない（時間帯の判定をずらす抜け道を防ぐ。2026-11-06）
    clock_ok = policy.clock_ok()
    game_unlocked = clock_ok and ((game_base and tasks_done) or eu_game or bool(exempt))
    site_unlocked = clock_ok and (tasks_done or eu_site or bool(exempt))

    def lock_at(gate, unlocked):
        """解除中なら、次に制限へ戻る時刻（ワーカーはこの時刻ちょうどに制限する。お知らせ lock_notice.py も読む）"""
        if not unlocked:
            return None
        return policy.next_lock_at(gate, now, goal_met=goal_met, tasks_done=tasks_done,
                                   eu=eu, exemptions=windows)

    snapshot = {"date": t, "tasks_done": tasks_done,
                "game_unlocked": game_unlocked, "site_unlocked": site_unlocked,
                "game_lock_at": lock_at("game", game_unlocked),
                "site_lock_at": lock_at("site", site_unlocked),
                "updated": now.strftime("%Y-%m-%d %H:%M:%S")}
    return {
        "date": t,
        "enabled": policy.block_active(settings, "site", now),
        "keywords": settings.get("site_block_list") or [],
        "required": td["must"],                 # [{id, title, checked, level, at, ...}]
        "habits": td["habits"],                 # [{id, title, start, end, checked, level, done, ...}]
        "periodic": td["periodic"],
        "keyboardWeekly": settings.get("keyboard_weekly") or "",
        "tasks_done": tasks_done,
        "goal_met": goal_met,                   # 勉強時間 ≥ 今日の目標（時間帯を除く）
        "game_window_open": window_open,        # ゲームができる時間帯（07:00〜21:00）の中か
        "game_base": game_base,                 # goal_met かつ 時間帯の中
        "study_minutes": study,                 # 数える分（タイマーの分のうちカメラで席にいた分。crud.study_minutes）
        "study_measured_minutes": crud.study_measured_minutes(db, t),   # タイマーで計測した分（表示用）
        "target_value": st["target_value"],
        "game_unlocked": game_unlocked,
        "exempt": exempt,                       # 面接などで特例中なら {title, start, end}
        "unlock_window": eu if (eu_game or eu_site) else None,  # 承認された解除が有効なら {date, gates, start, end}
        "game_window": dict(policy.GAME_WINDOW),
        "unlocked": site_unlocked,
        "site_unlocked": site_unlocked,
        "unlockedBy": ("tasks" if tasks_done else "exempt" if exempt else "emergency" if eu_site else ""),
        "remaining": td["remaining"],
        "game_lock_at": snapshot["game_lock_at"],
        "site_lock_at": snapshot["site_lock_at"],
        "snapshot": snapshot,
    }


def _reset_expired_switches(db: Session, today: str) -> None:
    """前の日にオフにした制限は、日付が変わったらオンに戻す（オフはその日だけ。2026-11-06）。
    ワーカーは日付で判断する（policy.block_active）ので、これは表示の設定をそろえるための書き戻し"""
    for gate, key in policy.SWITCH_KEYS.items():
        if crud.get_setting(db, key, True) is False and crud.get_setting(db, policy.OFF_DATE_KEYS[gate]) != today:
            crud.set_setting(db, key, True)
            crud.set_setting(db, policy.OFF_DATE_KEYS[gate], "")


def publish_gate(db: Session, now: datetime | None = None) -> dict:
    """判定を計算し、ワーカーが読む settings["gate_today"] を書く（commit は呼び出し側）。
    内容が変わったとき、または前回の書き込みから REFRESH_SEC 以上たったときだけ書く
    （updated はワーカーが「本体が動いているか」を見るのに使う＝ policy.gate_fresh）。戻り値は gate_state と同じ"""
    now = now or clock.now()
    db.flush()   # この要求の中で変えた内容（まだ commit 前）も判定に入れる
    _reset_expired_switches(db, now.date().isoformat())
    db.flush()
    state = gate_state(db, now)
    snapshot = state["snapshot"]
    prev = crud.get_setting(db, "gate_today") or {}
    changed = any(prev.get(k) != snapshot[k] for k in _SNAPSHOT_KEYS)
    try:
        age = (now - datetime.strptime(str(prev.get("updated"))[:19], "%Y-%m-%d %H:%M:%S")).total_seconds()
    except ValueError:
        age = None
    if changed or age is None or age >= REFRESH_SEC or age < 0:
        crud.set_setting(db, "gate_today", snapshot)
    return state


def unlock_request_dicts(db: Session, since: str = "") -> list[dict]:
    """解除申請の記録（新しい順）。画面に返す形 {ts, reason, gates, start, end, approved, judge}"""
    q = select(models.UnlockRequest).order_by(models.UnlockRequest.ts.desc(), models.UnlockRequest.id.desc())
    if since:
        q = q.where(models.UnlockRequest.ts >= since)
    return [{"ts": r.ts, "reason": r.reason, "gates": r.gates, "start": r.start, "end": r.end,
             "approved": r.approved, "judge": r.judge} for r in db.execute(q).scalars().all()]
