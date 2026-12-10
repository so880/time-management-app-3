"""🖥 PC で計測していた時間（読むだけ）。iPhone のタイマーの記録と同じ時間を二重に数えないために使う（2026-12-01）。

PC の計測：小窓の手のタイマー（widget_sessions の区間）・アプリの集中モード（いま動いているもの）・
自動のタイマー（services/autotimer の区間）・PC で書いた勉強の記録（終わった時刻から分数さかのぼった区間）。
iPhone のタイマーの記録（phone_inbox）は、このどれかと重なった分を数えない（記録の分から外す）。
iPhone の開始そのものを断るのは Apps Script 側の変更が要る（gas/ は別の担当）
"""
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock, crud, models, widget_sessions
from . import autotimer, quota


def _log_intervals(db: Session, a: float, b: float) -> list[tuple[float, float]]:
    """a〜b の日の、PC で書いた勉強の記録の区間（iPhone の記録は除く）"""
    try:
        d0 = datetime.fromtimestamp(a).date().isoformat()
        d1 = (datetime.fromtimestamp(b).date() + timedelta(days=1)).isoformat()
    except (OSError, OverflowError, ValueError):   # 1970年付近の時刻（Windows の fromtimestamp は失敗する）
        return []
    rows = db.execute(select(models.ActivityLog).where(models.ActivityLog.date >= d0, models.ActivityLog.date < d1,
                                                       models.ActivityLog.minutes > 0)).scalars().all()
    out = []
    for r in rows:
        if not crud.is_study_category(r.category) or (r.bgm or "") == quota.PHONE_BGM or quota.is_phone_title(r.content):
            continue
        try:
            end = datetime.strptime(str(r.date)[:19], "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            continue
        out.append((end - int(r.minutes) * 60, end))
    return out


def pc_intervals(db: Session, a: float, b: float, now_ts: float | None = None) -> list[tuple[float, float]]:
    """a〜b と重なる、PC で計測していた区間（重なりはまとめない）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    out = list(widget_sessions.all_intervals(db))
    out += autotimer.measured_intervals(db, now_ts)
    out += _log_intervals(db, a, b)
    st = crud.focus_view(db)
    if st.get("page") == "active" and st.get("current_task") and st.get("start_time"):
        out.append((float(st["start_time"]), now_ts))
    return [(max(a, x), min(b, y)) for x, y in out if y > a and x < b]


def subtract(a: float, b: float, cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """区間 a〜b から cuts を除いた残り（古い順）"""
    parts = [(a, b)]
    for x, y in sorted(cuts):
        nxt = []
        for p, q in parts:
            if y <= p or x >= q:
                nxt.append((p, q))
                continue
            if x > p:
                nxt.append((p, x))
            if y < q:
                nxt.append((y, q))
        parts = nxt
    return [(p, q) for p, q in parts if q > p]
