"""時間割（曜日別の繰り返し予定）・休講・曜日振替の API と、「その日の時間割」の共通の計算（blocks_for）。"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models, schemas
from .database import get_db
from .life_days import HABIT_CAT, day_info, day_infos

router = APIRouter()


# ---------- 入力の型 ----------
class ScheduleBlockBody(BaseModel):
    weekday: schemas.Weekday   # 月=0 ... 日=6
    start: schemas.HHMM        # "HH:MM"
    end: schemas.HHMM
    title: str
    category: str = "大学"
    enabled: bool = True
    room: str = ""          # 教室などのメモ


class CancelToggleBody(BaseModel):
    date: schemas.DateStr   # "YYYY-MM-DD"
    block_id: int


class OverrideBody(BaseModel):
    date: schemas.DateStr                       # "YYYY-MM-DD"
    mode: Literal["holiday", "weekday", "clear"]  # clear=振替を取り消す
    weekday: schemas.Weekday | None = None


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


# ---------- 時間割（繰り返し予定） ----------
@router.get("/api/life/schedule")
def list_schedule(db: Session = Depends(get_db)):
    rows = db.execute(
        select(models.ScheduleBlock)
        .order_by(models.ScheduleBlock.weekday, models.ScheduleBlock.start)
    ).scalars().all()
    return [schedule_dict(r) for r in rows]


@router.post("/api/life/schedule")
def create_schedule(body: ScheduleBlockBody, db: Session = Depends(get_db)):
    row = models.ScheduleBlock(**body.model_dump())
    db.add(row)
    db.commit()
    return schedule_dict(row)


@router.put("/api/life/schedule/{block_id}")
def update_schedule(block_id: int, body: ScheduleBlockBody, db: Session = Depends(get_db)):
    row = db.get(models.ScheduleBlock, block_id)
    if row is None:
        raise HTTPException(status_code=404, detail="時間割が見つかりません")
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    db.commit()
    return schedule_dict(row)


@router.delete("/api/life/schedule/{block_id}")
def delete_schedule(block_id: int, db: Session = Depends(get_db)):
    row = db.get(models.ScheduleBlock, block_id)
    if row is not None:
        db.delete(row)
        db.commit()
    return {"ok": True}


# ---------- 休講 ----------
@router.post("/api/life/cancel_toggle")
def toggle_cancellation(body: CancelToggleBody, db: Session = Depends(get_db)):
    """その日のその授業の休講を切り替える（あれば解除・なければ登録）"""
    if db.get(models.ScheduleBlock, body.block_id) is None:
        raise HTTPException(status_code=404, detail="時間割が見つかりません")
    row = db.execute(
        select(models.ScheduleCancellation)
        .where(models.ScheduleCancellation.date == body.date,
               models.ScheduleCancellation.block_id == body.block_id)
    ).scalars().first()
    if row is None:
        db.add(models.ScheduleCancellation(date=body.date, block_id=body.block_id))
        cancelled = True
    else:
        db.delete(row)
        cancelled = False
    db.commit()
    return {"cancelled": cancelled}


# ---------- 曜日振替の登録・削除 ----------
@router.post("/api/life/override")
def set_override(body: OverrideBody, db: Session = Depends(get_db)):
    """日付単位の曜日振替を設定（例：祝日の振替で月曜日程／臨時休講日）"""
    row = db.execute(
        select(models.DayOverride).where(models.DayOverride.date == body.date)
    ).scalars().first()
    if body.mode == "clear":
        if row is not None:
            db.delete(row)
            db.commit()
    else:
        if body.mode == "weekday" and body.weekday is None:
            raise HTTPException(status_code=422, detail="weekday（月=0〜日=6）を指定してください")
        if row is None:
            db.add(models.DayOverride(date=body.date, mode=body.mode, weekday=body.weekday))
        else:
            row.mode = body.mode
            row.weekday = body.weekday
        db.commit()
    return day_info(db, body.date)
