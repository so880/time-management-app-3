"""月カレンダー（/api/life/calendar）と1日分まとめ（/api/life/day、タイムライン用）の API。
"""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, jobs_api, models, schemas
from .database import get_db
from .life_days import day_info, day_infos
from .life_events import event_dict, list_entries, list_events
from .life_habits import habit_blocks_for
from .life_pc import pc_sessions_for_date
from .life_days import blocks_between, blocks_for
from .services import sheet_view

router = APIRouter()


# ---------- 月カレンダー ----------
@router.get("/api/life/calendar")
def calendar_month(month: schemas.MonthStr, db: Session = Depends(get_db)):
    """月カレンダー用：各日の 祝日/振替・単発予定・課題期限・授業コマ数 をまとめて返す（月の分をまとめて読む）"""
    first, last_day = clock.month_range(month)
    n_days = (last_day - first).days + 1

    # 月内の単発予定・課題・休講・振替をまとめて取得
    m_start = first.isoformat()
    m_end = last_day.isoformat()
    events_by_day: dict[str, list] = {}
    for ev in db.execute(
        select(models.LifeEvent)
        .where(models.LifeEvent.date >= m_start, models.LifeEvent.date <= m_end)
        .order_by(models.LifeEvent.start)
    ).scalars().all():
        events_by_day.setdefault(ev.date, []).append(event_dict(ev))
    asg_by_day: dict[str, list] = {}
    for a in db.execute(
        select(models.Assignment)
        .where(models.Assignment.due_date >= m_start, models.Assignment.due_date <= m_end)
        .order_by(models.Assignment.id)
    ).scalars().all():
        asg_by_day.setdefault(a.due_date, []).append(
            {"id": a.id, "title": a.title, "progress": a.progress,
             "done": a.progress >= 100, "recurring": a.recurring_id is not None,
             "category": a.category or "その他"})
    infos = day_infos(db, m_start, m_end)
    classes_by_day = blocks_between(db, m_start, m_end, "大学", infos)

    # 就活の日程（期間ものは各日に展開する）
    jobs_by_day: dict[str, list] = {}
    for je in jobs_api.events_between(db, m_start, m_end):
        j_start = je["date"]
        j_end = je["endDate"] or je["date"]
        if j_end < j_start:
            j_start, j_end = j_end, j_start
        for d in clock.iter_days(max(j_start, m_start), min(j_end, m_end)):
            jobs_by_day.setdefault(d, []).append(je)

    # Googleメインカレンダーの予定（読み取り専用。5分ごとに取り込んだもの）と、シートの予定・締切（2026-12-03）。
    # シートから写した Google の予定は、代わりに出すシートの行があれば出さない（二重にしない：services/sheet_view）。
    # Notion の予定は出さない（Notion の取り込みは止めた：2026-12-03 依頼者の決定 6）
    google_by_day, sheet_by_day = sheet_view.calendar_between(db, m_start, m_end)

    days = []
    for i in range(n_days):
        d = (first + timedelta(days=i)).isoformat()
        info = infos[d]
        classes = [b for b in classes_by_day[d] if not b["cancelled"]]
        days.append({
            "date": d,
            **info,
            "events": events_by_day.get(d, []),
            "assignments": asg_by_day.get(d, []),
            "jobs": jobs_by_day.get(d, []),
            "google": google_by_day.get(d, []),
            "sheet": sheet_by_day.get(d, []),
            "class_count": len(classes),
            "class_titles": [b["title"] for b in classes][:4],
        })
    return {"month": month, "days": days}


# ---------- 1日分まとめ ----------
@router.get("/api/life/day")
def get_day(date: schemas.DateStr, db: Session = Depends(get_db)):
    """タイムライン用：その日の予定・実績・勉強記録・PC使用をまとめて返す。

    時間割は 実効曜日（祝日・振替を反映）で選ぶ（休講は cancelled=True で残す）。
    """
    info = day_info(db, date)
    schedule = blocks_for(db, date)
    schedule.extend(habit_blocks_for(db, date))  # 習慣（id は負の値）
    schedule.sort(key=lambda x: x["start"])
    events = list_events(date, db)
    entries = list_entries(date, db)

    # 勉強アプリの記録（activity_log）→ 「日付」列は終了時刻なので開始を逆算
    study = []
    logs = db.execute(
        select(models.ActivityLog).where(models.ActivityLog.date.like(date + "%"))
        .order_by(models.ActivityLog.id)
    ).scalars().all()
    for r in logs:
        if r.minutes <= 0:
            continue
        try:
            end_dt = datetime.strptime(r.date, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        start_dt = end_dt - timedelta(minutes=r.minutes)
        study.append({
            "start": start_dt.strftime("%H:%M"),
            "end": end_dt.strftime("%H:%M"),
            "title": r.content,
            "category": r.category,
            "minutes": r.minutes,
        })

    google, sheet = sheet_view.calendar_for(db, date)
    return {
        "date": date,
        **info,  # weekday / effective_weekday / is_holiday / holiday_name / override
        "schedule": schedule,
        "events": events,
        "google": google,  # Googleメインカレンダー（表示専用。シートから写したものは除く）
        # シートの予定（予定タブ）・締切（やること）。表示と空き時間の計算だけ（制限・特例には使わない）
        "sheet": sheet,
        "entries": entries,
        "study": study,
        "pc": pc_sessions_for_date(db, date),
    }
