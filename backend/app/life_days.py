"""祝日・曜日振替（その日に「どの曜日の時間割」を使うか）と、ライフ機能で共通の定数。

API（ルート）を持たないので、todo_api・gcal_sync・presence_api などどこから読み込んでも
import の循環が起きない。
"""
from datetime import date as date_cls

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, models

# 日本の祝日判定（pip install jpholiday。未導入でも動くフォールバック付き）
try:
    import jpholiday
except ImportError:
    jpholiday = None

HABIT_CAT = "習慣"   # 時間割・タイムライン・GCal 上での表示カテゴリ名（データは todo_items）


def _info(d: date_cls, ov) -> dict:
    """1日分の情報（ov はその日の DayOverride か None）"""
    real_wd = d.weekday()
    holiday_name = jpholiday.is_holiday_name(d) if jpholiday else None
    if ov is not None:
        eff = 5 if ov.mode == "holiday" else int(ov.weekday if ov.weekday is not None else real_wd)
        ov_dict = {"id": ov.id, "date": ov.date, "mode": ov.mode, "weekday": ov.weekday}
    elif holiday_name and real_wd < 5:
        eff = 5  # 祝日は土日と同じ扱い（土曜の時間割＝生活リズムのみ）
        ov_dict = None
    else:
        eff = real_wd
        ov_dict = None
    return {
        "weekday": real_wd,
        "effective_weekday": eff,
        "is_holiday": bool(holiday_name),
        "holiday_name": holiday_name,
        "override": ov_dict,
    }


def day_infos(db: Session, start: str, end: str) -> dict[str, dict]:
    """start〜end（両端を含む "YYYY-MM-DD"）の各日の day_info（振替はまとめて1回で読む）。
    不正な日付は ValueError"""
    d0, d1 = date_cls.fromisoformat(start), date_cls.fromisoformat(end)
    overrides = {ov.date: ov for ov in db.execute(
        select(models.DayOverride).where(models.DayOverride.date >= start, models.DayOverride.date <= end)
    ).scalars().all()}
    return {d: _info(date_cls.fromisoformat(d), overrides.get(d)) for d in clock.iter_days(d0, d1)}


def day_info(db: Session, date: str) -> dict:
    """その日の 実効曜日（effective_weekday）と祝日・振替情報を返す。

    優先順位：
      1. 手動の振替（day_overrides）… holiday=土曜日程扱い / weekday=指定曜日の日程
      2. 祝日（jpholiday）… 平日でも土曜と同じ扱い（生活リズムのみ）
      3. 通常のカレンダー曜日
    """
    return day_infos(db, date, date)[date_cls.fromisoformat(date).isoformat()]


def is_day_off(info: dict) -> bool:
    """休日（土日・祝日・振替で休日扱いの日）か。振替で平日の時間割になった日は平日"""
    return info["effective_weekday"] >= 5


# ---------- 変換 ----------
def schedule_dict(r: models.ScheduleBlock) -> dict:
    return {"id": r.id, "weekday": r.weekday, "start": r.start, "end": r.end,
            "title": r.title, "category": r.category, "enabled": r.enabled,
            "room": r.room or ""}


# ---------- その日の時間割（共通の計算） ----------
def blocks_between(db: Session, start: str, end: str, category: str | None = None,
                   infos: dict | None = None) -> dict[str, list[dict]]:
    """start〜end の各日の時間割 {日付: [schedule_dict ＋ "cancelled"]}（開始の早い順）。
    - 実効曜日（祝日・振替を反映：life_days.day_info）の有効なブロックだけ
    - 習慣（category=習慣）の古いブロックは含めない（習慣は todo_items から：life_habits.habit_blocks_for）
    - category を指定すればそのカテゴリだけ（"大学" など）
    - 休講の日は "cancelled": True を付ける（消さない。表示の側で選ぶ）
    時間割・休講・振替はまとめて読む（日数ぶん問い合わせない）"""
    infos = infos or day_infos(db, start, end)
    q = select(models.ScheduleBlock).where(models.ScheduleBlock.enabled == True,  # noqa: E712
                                           models.ScheduleBlock.category != HABIT_CAT)
    if category is not None:
        q = q.where(models.ScheduleBlock.category == category)
    by_wd: dict[int, list] = {}
    for b in db.execute(q.order_by(models.ScheduleBlock.start, models.ScheduleBlock.id)).scalars().all():
        by_wd.setdefault(b.weekday, []).append(b)
    cancelled: dict[str, set] = {}
    for c in db.execute(select(models.ScheduleCancellation).where(
            models.ScheduleCancellation.date >= start, models.ScheduleCancellation.date <= end)).scalars().all():
        cancelled.setdefault(c.date, set()).add(c.block_id)
    out = {}
    for day, info in infos.items():
        out[day] = [{**schedule_dict(b), "cancelled": b.id in cancelled.get(day, set())}
                    for b in by_wd.get(info["effective_weekday"], [])]
    return out


def blocks_for(db: Session, day: str, category: str | None = None) -> list[dict]:
    """その日の時間割（blocks_between の1日分）"""
    return blocks_between(db, day, day, category)[day]
