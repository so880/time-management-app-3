"""集計の API：最近の傾向・平均勉強時間・日次サマリー・週次レポート。

「その日のノルマが終わったか」は quota.quota_status_range（解放判定と同じ判定）を使う。
いくつもの日を集計するときは、表をまとめて読んでから日ごとに分ける（日数ぶん問い合わせない）。
"""
from datetime import date as date_cls, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, crud, models, policy, schemas
from .database import get_db
from .life_days import day_infos, is_day_off
from .life_days import blocks_between
from .services import gate, quota

router = APIRouter()


# ---------- 📈 最近の傾向 ----------
@router.get("/api/stats/recent")
def stats_recent(days: int = 14, db: Session = Depends(get_db)):
    """📈 最近の傾向（ホームの折れ線グラフ用）。1日ごとに
    勉強分（study_min＝数える分。計測した分は study_measured_min）・習慣の達成率（完了だけ。着手は数えない）・
    ノルマ達成・stop_all（緊急解除）の有無を返す。
    gate_done はその日のノルマ（必須＋解放条件に入る習慣）が終わったか（解放判定と同じ判定。何も無い日は None）"""
    days = max(1, min(days, 60))
    today = clock.today()
    since = (today - timedelta(days=days - 1)).isoformat()
    study = crud.study_minutes_by_day(db, since, today.isoformat(), credited=True)   # 数える分（ホームと同じ）
    measured = crud.study_minutes_by_day(db, since, today.isoformat())                # 計測した分（副の数字）
    qs = quota.quota_status_range(db, since, today.isoformat())
    stop_days = {str(x["ts"])[:10] for x in gate.unlock_request_dicts(db, since)}
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        ds = d.isoformat()
        q = qs[ds]
        habits = q["habits"]
        # 完了（full）だけを数える。着手（min）は達成率を満たさない（2026-11-08 依頼者の決定。習慣の一覧・ホームと同じ）
        done = sum(1 for h in habits if h["done"])
        out.append({
            "date": ds,
            "label": clock.weekday_label(d),
            "study_min": study.get(ds, 0),
            "study_measured_min": measured.get(ds, 0),
            "habit_rate": round(done / len(habits) * 100) if habits else None,
            "habit_done": done, "habit_due": len(habits),
            "gate_done": q["done"] if q["has_items"] else None,
            "gate_checked": sum(1 for m in q["must"] if m["checked"]),
            "gate_total": len(q["must"]),
            "stopped": ds in stop_days,
        })
    return out


# ---------- 📊 平均勉強時間（曜日別・平日/休日・月別） ----------
@router.get("/api/stats/study_averages")
def study_averages(days: int = 90, db: Session = Depends(get_db)):
    """直近days日間の勉強時間（数える分＝席にいた時間。計測した分は measured_* に添える）を、
    曜日別・平日/休日別・月別の「1日平均」で返す。

    平均は「勉強しなかった日も0分として含める」。
    休日 = 土日＋祝日＋振替で休日扱いの日（life_days.day_info。振替で平日の時間割になった日は平日）。
    月別は直近6ヶ月（今月は経過日数で割る）。
    """
    days = max(1, min(days, 366))
    today = clock.today()
    since = today - timedelta(days=days - 1)
    first_month, _ = clock.month_range(_shift_month(today, -5))
    start = min(since, first_month)
    # 日付ごとの勉強分数（数える分＝ホームと同じ。数え方は crud.study_minutes_by_day に統一）。
    # 計測した分は副の数字（measured_*）。月別の分もまとめて1回で読む
    per_day = crud.study_minutes_by_day(db, start.isoformat(), today.isoformat(), credited=True)
    per_day_measured = crud.study_minutes_by_day(db, start.isoformat(), today.isoformat())
    infos = day_infos(db, since.isoformat(), today.isoformat())

    wd_total = [0] * 7
    wd_measured = [0] * 7
    wd_count = [0] * 7
    work_total = work_count = holi_total = holi_count = 0
    work_measured = holi_measured = 0
    d = since
    while d <= today:
        m = per_day.get(d.isoformat(), 0)
        mm = per_day_measured.get(d.isoformat(), 0)
        wd_total[d.weekday()] += m
        wd_measured[d.weekday()] += mm
        wd_count[d.weekday()] += 1
        if is_day_off(infos[d.isoformat()]):
            holi_total += m
            holi_measured += mm
            holi_count += 1
        else:
            work_total += m
            work_measured += mm
            work_count += 1
        d += timedelta(days=1)

    # 月別（直近6ヶ月）：その月の経過日数で割った1日平均
    months = []
    for k in range(5, -1, -1):
        ym = _shift_month(today, -k)
        first, last = clock.month_range(ym)
        total = sum(v for key, v in per_day.items() if key.startswith(ym))
        total_measured = sum(v for key, v in per_day_measured.items() if key.startswith(ym))
        days_in = today.day if ym == today.strftime("%Y-%m") else (last - first).days + 1
        months.append({"ym": ym, "label": f"{first.month}月",
                       "avg": round(total / days_in) if days_in else 0,
                       "total": total, "measured_total": total_measured})

    return {
        "days": days,
        "weekday": [
            {"weekday": i, "label": clock.WEEKDAY_JA[i],
             "avg": round(wd_total[i] / wd_count[i]) if wd_count[i] else 0,
             "measured_avg": round(wd_measured[i] / wd_count[i]) if wd_count[i] else 0}
            for i in range(7)
        ],
        "workday_avg": round(work_total / work_count) if work_count else 0,
        "holiday_avg": round(holi_total / holi_count) if holi_count else 0,
        "workday_measured_avg": round(work_measured / work_count) if work_count else 0,
        "holiday_measured_avg": round(holi_measured / holi_count) if holi_count else 0,
        "months": months,
    }


def _shift_month(d: date_cls, k: int) -> str:
    """d の月から k か月ずらした "YYYY-MM" """
    n = d.year * 12 + (d.month - 1) + k
    return f"{n // 12}-{n % 12 + 1:02d}"


# ---------- 集計（日次サマリー・週次レポート） ----------
def _block_minutes(start: str, end: str, morning_part: bool) -> int:
    """予定のその日の分（日またぎは日ごとに分ける）。
    morning_part=True は前日のブロックの 0:00〜end の部分（日またぎのときだけ）"""
    s, e = policy.parse_hm(start) or 0, policy.parse_hm(end) or 0
    if morning_part:
        return e if e <= s else 0
    return (e - s) if e > s else (1440 - s)  # 日またぎは当日は start〜24:00


class _RangeData:
    """start〜end の集計に使う表をまとめて読んだもの（日ごとに問い合わせない）"""

    def __init__(self, db: Session, start: str, end: str):
        prev = clock.shift_day(start, -1)   # 前日の日またぎの朝側も使う
        self.infos = day_infos(db, prev, end)
        self.blocks = blocks_between(db, prev, end, infos=self.infos)
        self.events: dict[str, list] = {}
        for ev in db.execute(select(models.LifeEvent).where(models.LifeEvent.date >= start,
                                                            models.LifeEvent.date <= end)).scalars().all():
            self.events.setdefault(ev.date, []).append(ev)
        self.entries: dict[str, list] = {}
        for en in db.execute(select(models.LifeEntry).where(models.LifeEntry.date >= start,
                                                            models.LifeEntry.date <= end)).scalars().all():
            self.entries.setdefault(en.date, []).append(en)
        self.logs: dict[str, list] = {}
        nxt = clock.shift_day(end, 1)
        for r in db.execute(select(models.ActivityLog).where(models.ActivityLog.date >= start,
                                                             models.ActivityLog.date < nxt)).scalars().all():
            self.logs.setdefault(str(r.date)[:10], []).append(r)
        # PC 使用：期間に重なるものを1回で読み、日ごとに切り詰める
        s0 = datetime.strptime(start, "%Y-%m-%d").timestamp()
        e0 = datetime.strptime(nxt, "%Y-%m-%d").timestamp()
        self.pc = db.execute(select(models.PcSession).where(models.PcSession.end_ts > s0,
                                                            models.PcSession.start_ts < e0)).scalars().all()

    def pc_for(self, day: str) -> list[tuple[str, float, float]]:
        ds = datetime.strptime(day, "%Y-%m-%d").timestamp()
        de = ds + 86400
        return [(s.app, max(s.start_ts, ds), min(s.end_ts, de)) for s in self.pc
                if s.end_ts > ds and s.start_ts < de]


def _day_stats(data: _RangeData, date: str) -> dict:
    """1日分のカテゴリ別合計（分）などを計算する。

    - 予定（時間割・単発）：日またぎ（睡眠23:00〜6:30等）は日ごとに分割して計上
      （前日の日またぎブロックの朝側も当日に含める）
    - 実績（手入力）・勉強アプリの記録・PC使用も合算
    - 時間割は実効曜日（祝日・振替を反映）で選ぶ
    """
    prev_date = clock.shift_day(date, -1)
    cat: dict[str, int] = {}
    planned = 0  # 睡眠を除く「予定で埋まっている時間」

    def add(category: str, minutes: int) -> None:
        if minutes > 0:
            cat[category] = cat.get(category, 0) + minutes

    # 時間割（当日ぶん＋前日の日またぎの朝側。前日分の休講は数えない）
    for day, morning in ((date, False), (prev_date, True)):
        for b in data.blocks.get(day, []):
            if morning and (policy.parse_hm(b["end"]) or 0) > (policy.parse_hm(b["start"]) or 0):
                continue  # 日またぎでない前日ブロックは無関係
            if not morning and b["cancelled"]:
                continue  # 休講
            m = _block_minutes(b["start"], b["end"], morning)
            add(b["category"], m)
            if b["category"] != "睡眠":
                planned += m

    # 単発予定
    for ev in data.events.get(date, []):
        m = _block_minutes(ev.start, ev.end, False)
        add(ev.category, m)
        if ev.category != "睡眠":
            planned += m

    # 手入力の実績
    recorded_free = 0
    for en in data.entries.get(date, []):
        m = _block_minutes(en.start, en.end, False)
        add(en.category, m)
        recorded_free += m

    # 勉強アプリの記録。勉強時間（study_minutes）は数える分（席にいた時間。ホームと同じ crud.study_minutes の数え方）、
    # 計測した分は study_measured_minutes（副の数字）。時間の使い方（categories・記録した時間）は計測した分のまま
    study_minutes = 0
    study_measured = 0
    refresh_minutes = 0
    for r in data.logs.get(date, []):
        if r.minutes <= 0:
            continue
        if crud.is_study_category(r.category):
            add("勉強", r.minutes)
            study_measured += r.minutes
            study_minutes += r.minutes if r.credited_minutes is None else r.credited_minutes
            recorded_free += r.minutes
        elif crud.is_refresh_category(r.category):
            add("気分転換", r.minutes)
            refresh_minutes += r.minutes
            recorded_free += r.minutes

    # PC使用（アプリ別・カテゴリ集計とは別枠）
    pc_apps: dict[str, int] = {}
    pc_total = 0
    for app, s, e in data.pc_for(date):
        m = int((e - s) / 60)
        if m <= 0:
            continue
        app = app.lower().removesuffix(".exe")
        pc_apps[app] = pc_apps.get(app, 0) + m
        pc_total += m

    sleep = cat.get("睡眠", 0)
    free = max(0, 1440 - sleep - planned)
    unrecorded = max(0, free - recorded_free)

    return {
        "date": date,
        "categories": cat,
        "planned_minutes": planned,
        "sleep_minutes": sleep,
        "free_minutes": free,
        "recorded_free_minutes": min(recorded_free, free) if free else recorded_free,
        "unrecorded_minutes": unrecorded,
        "study_minutes": study_minutes,
        "study_measured_minutes": study_measured,
        "refresh_minutes": refresh_minutes,
        "pc_total_minutes": pc_total,
        "pc_apps": sorted(
            [{"app": a, "minutes": m} for a, m in pc_apps.items()],
            key=lambda x: -x["minutes"])[:8],
    }


def _money_day(db: Session, date: str) -> dict:
    """その日の支出（金銭管理・通常支出のみ）"""
    rows = db.execute(
        select(models.MoneyEntry)
        .where(models.MoneyEntry.kind == "spend", models.MoneyEntry.date == date)
        .order_by(models.MoneyEntry.amount.desc())
    ).scalars().all()
    return {
        "total": sum(r.amount for r in rows),
        "count": len(rows),
        "items": [{"detail": r.detail or r.category, "category": r.category,
                   "amount": r.amount} for r in rows[:5]],
    }


@router.get("/api/life/summary")
def day_summary(date: schemas.DateStr, db: Session = Depends(get_db)):
    """日次サマリー（指定の日＋比較用に前日も返す。支出も含む）"""
    prev = clock.shift_day(date, -1)
    data = _RangeData(db, prev, date)
    target = _day_stats(data, date)
    previous = _day_stats(data, prev)
    target["money"] = _money_day(db, date)
    previous["money"] = _money_day(db, prev)
    return {"today": target, "yesterday": previous}   # キーの名前は画面との約束（指定の日／その前日）


@router.get("/api/life/week")
def week_summary(date: schemas.DateStr, db: Session = Depends(get_db)):
    """週次レポート（その日付を含む月曜はじまりの1週間）"""
    d = date_cls.fromisoformat(date)
    monday = d - timedelta(days=d.weekday())
    week_start = monday.isoformat()
    week_end = (monday + timedelta(days=6)).isoformat()
    data = _RangeData(db, week_start, week_end)
    days = []
    pc_apps: dict[str, int] = {}
    for i in range(7):
        st = _day_stats(data, (monday + timedelta(days=i)).isoformat())
        days.append(st)
        for a in st["pc_apps"]:
            pc_apps[a["app"]] = pc_apps.get(a["app"], 0) + a["minutes"]

    # 課題：今週期限のもの
    asg = db.execute(
        select(models.Assignment)
        .where(models.Assignment.due_date >= week_start,
               models.Assignment.due_date <= week_end)
    ).scalars().all()
    today = clock.today_str()
    # 今週の支出（金銭管理・通常支出）
    money_rows = db.execute(
        select(models.MoneyEntry)
        .where(models.MoneyEntry.kind == "spend",
               models.MoneyEntry.date >= week_start,
               models.MoneyEntry.date <= week_end)
    ).scalars().all()
    money_by_cat: dict[str, float] = {}
    for r in money_rows:
        money_by_cat[r.category] = money_by_cat.get(r.category, 0) + r.amount

    return {
        "week_start": week_start,
        "week_end": week_end,
        "days": days,
        "money_total": sum(r.amount for r in money_rows),
        "money_by_category": sorted(
            [{"category": c, "amount": a} for c, a in money_by_cat.items()],
            key=lambda x: -x["amount"])[:6],
        "study_total": sum(x["study_minutes"] for x in days),                     # 数える分
        "study_measured_total": sum(x["study_measured_minutes"] for x in days),   # 計測した分
        "pc_apps": sorted(
            [{"app": a, "minutes": m} for a, m in pc_apps.items()],
            key=lambda x: -x["minutes"])[:8],
        "assignments": {
            "total": len(asg),
            "done": sum(1 for a in asg if a.progress >= 100),
            "overdue": sum(1 for a in asg if a.progress < 100 and a.due_date < today),
        },
    }
