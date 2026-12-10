"""保存済みの Google の予定（google_events テーブル。gcal_sync.pull_google_events が書く）を読む。

解放判定の特例（services.gate）・カレンダー・ブリーフィング・在席判定が使う（読むだけ）。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock, models


def google_events_between(db: Session, start: str, end: str) -> dict[str, list]:
    """保存済みのGoogle予定を {日付: [予定...]} で返す（期間ものは各日に展開）"""
    rows = db.execute(select(models.GoogleEvent).where(models.GoogleEvent.date <= end,
                                                       models.GoogleEvent.end_date >= start)).scalars().all()
    out: dict[str, list] = {}
    for r in rows:
        ev = {"id": r.event_id, "title": r.title, "allday": bool(r.allday), "date": r.date,
              "endDate": r.end_date, "start": r.start, "end": r.end, "location": r.location,
              "created": r.created, "recurring": r.recurring, "ownedByMe": r.owned_by_me,
              # シートの写しが作った予定の印（T…・E…。形の違う印は "?"。無ければ ""。2026-12-03 版6）
              "sheetId": r.sheet_id or ""}
        s = max(ev.get("date", ""), start)
        e = min(ev.get("endDate") or ev.get("date", ""), end)
        if not s or not e or e < s:
            continue
        try:
            days = clock.iter_days(s, e)
        except ValueError:
            continue
        for d in days:
            out.setdefault(d, []).append(ev)
    for lst in out.values():
        lst.sort(key=lambda x: (not x["allday"], x["start"]))  # 終日→時刻順
    return out


def google_events_for(db: Session, date: str) -> list:
    return google_events_between(db, date, date).get(date, [])
