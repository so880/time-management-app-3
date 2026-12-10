"""「疲れた」の記録（表 fatigue_marks。2026-12-03 依頼者の決定 5。版7）。

依頼者の言葉：「記録をやっぱり取りたいから、どこで疲れたになるのかの記録を取るために疲れた（ボタン）」。
- 計測中（小窓・集中モード）に押すと、その時刻・何を計測していたか（シートのやることの ID があればそれも）・
  始めてから何分か・その時点の数えた分を残す（widget_api の POST /api/fatigue が、本体の知っている計測の様子から作る）
- 押してもタイマーは止めない（止めるかは本人が別に決める）。押しまちがいは消せる（remove）
- あとで「何分くらいで疲れるか」「どのやることで疲れるか」を見る（summary。その他 › 疲れた の画面）
- 制限・数え方・解放の判定には使わない（記録だけ）
"""
import statistics

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import clock, models

SUMMARY_DAYS = 30        # 集計の初期の期間（日）
UNDO_SEC = 15            # 押したあと「取り消す」を出しておく秒（小窓・集中モード。一覧からはいつでも消せる）
SOURCES = ("widget", "app")


def add(db: Session, *, ts: float, source: str, task: str, category: str = "", sheet_task_id: str = "",
        started_ts: float | None = None, credited_min: int | None = None) -> models.FatigueMark:
    elapsed = max(0, int((ts - started_ts) // 60)) if started_ts else 0
    row = models.FatigueMark(ts=ts, date=clock.today_str(clock.from_timestamp(ts)),
                             source=source if source in SOURCES else "", task=str(task or "")[:200],
                             category=str(category or "")[:30], sheet_task_id=str(sheet_task_id or "")[:20],
                             started_ts=started_ts, elapsed_min=elapsed, credited_min=credited_min)
    db.add(row)
    db.flush()
    return row


def remove(db: Session, mark_id: int) -> bool:
    """押しまちがいを消す（行を消す）。消したら True"""
    return bool(db.execute(delete(models.FatigueMark).where(models.FatigueMark.id == int(mark_id))).rowcount)


def mark_dict(r: models.FatigueMark) -> dict:
    return {"id": r.id, "ts": r.ts, "date": r.date, "at": clock.hm(clock.from_timestamp(r.ts)),
            "source": r.source, "task": r.task, "category": r.category, "sheet_task_id": r.sheet_task_id,
            "elapsed_min": r.elapsed_min, "credited_min": r.credited_min}


def _med(values: list[int]) -> int | None:
    return int(round(statistics.median(values))) if values else None


def summary(db: Session, days: int = SUMMARY_DAYS, today: str | None = None) -> dict:
    """直近 days 日の記録と集計：何分くらいで疲れるか（始めてからの分の中央値・平均）・やることごと・時刻ごと"""
    days = max(1, min(int(days or SUMMARY_DAYS), 365))
    today = today or clock.today_str()
    start = clock.shift_day(today, -(days - 1))
    rows = db.execute(select(models.FatigueMark).where(models.FatigueMark.date >= start,
                                                       models.FatigueMark.date <= today)
                      .order_by(models.FatigueMark.ts.desc())).scalars().all()
    elapsed = [r.elapsed_min for r in rows if r.started_ts]
    by_task: dict[str, list[int]] = {}
    for r in rows:
        by_task.setdefault(r.task or "（項目なし）", []).append(r.elapsed_min)
    by_hour = [0] * 24
    for r in rows:
        by_hour[clock.from_timestamp(r.ts).hour] += 1
    return {
        "from": start, "to": today, "days": days, "count": len(rows),
        "median_elapsed": _med(elapsed),
        "avg_elapsed": int(round(sum(elapsed) / len(elapsed))) if elapsed else None,
        "by_task": sorted(({"task": k, "count": len(v), "median_elapsed": _med(v)} for k, v in by_task.items()),
                          key=lambda x: (-x["count"], x["task"])),
        "by_hour": by_hour,
        "marks": [mark_dict(r) for r in rows],
    }
