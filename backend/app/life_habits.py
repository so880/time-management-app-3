"""習慣（todo_items kind=habit ＋ todo_completions）の一覧・登録・削除・履歴の API（/api/habits）。

画面の習慣タブが名前（title）で呼ぶ入口。中身は todo_api の番号（id）で扱う処理に任せる
（登録＝quota.upsert_habit、削除＝quota.delete_item_by_id。判定を二重に持たない）。
やることの判定そのもの（今日の習慣・完了状態）は todo_api にある。todo_api は life_api を
関数の中で読み込むため、ここでも todo_api は関数の中で読み込む（import の循環を避ける）。
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, crud, models, policy, schemas
from .database import get_db
from .life_days import HABIT_CAT
from .services import habit_options, quota
from .services import gate

router = APIRouter()


class HabitBody(BaseModel):
    title: str
    start: schemas.OptHHMM = ""                       # "HH:MM"（空＝時間帯なし）
    end: schemas.OptHHMM = ""
    weekdays: list[schemas.Weekday] = Field(min_length=1)   # 月=0 ... 日=6（複数選択）


class HabitMinActionBody(BaseModel):
    title: str
    text: str               # 「5分だけ着手」の最小単位の文言（空で削除）


def habit_blocks_for(db: Session, date_str: str) -> list[dict]:
    """その日に実施予定の習慣を「時間割ブロック風」の dict で返す
    （今日のまとめの timetable・1日分まとめの schedule に混ぜて表示するため）。
    id は時間割ブロックと衝突しないよう負の値（-item_id）にする"""
    wd = quota.habit_weekday(date_str)
    return [{"id": -it.id, "weekday": wd, "start": it.start or "", "end": it.end or "", "title": it.title,
             "category": HABIT_CAT, "enabled": True, "room": "", "cancelled": False}
            for it in quota.habits_for_date(db, date_str) if it.start and it.end]


def _habit_rates(db: Session, items: list, days: int, today) -> dict[int, dict]:
    """直近days日間の達成率（予定されていた日のうち何日完了したか。着手（min）は数えない：2026-11-08 依頼者の決定）
    {item_id: {...}}。完了記録はまとめて1回で読む"""
    since = (today - timedelta(days=days - 1)).isoformat()
    done_days: dict[int, set] = {}
    for c in db.execute(select(models.TodoCompletion).where(models.TodoCompletion.date >= since)).scalars().all():
        if (c.level or "full") == "full":
            done_days.setdefault(c.item_id, set()).add(c.date)
    out = {}
    for it in items:
        expected = sum(1 for i in range(days) if quota.habit_due_on(it, (today - timedelta(days=i)).isoformat()))
        if expected == 0:
            out[it.id] = {"done": 0, "expected": 0, "rate": None}
            continue
        done = min(len(done_days.get(it.id, ())), expected)
        out[it.id] = {"done": done, "expected": expected, "rate": round(done / expected * 100)}
    return out


@router.get("/api/habits")
def list_habits(db: Session = Depends(get_db)):
    """習慣一覧（時間・曜日・7日/30日の達成率・今日の分のチェック状態）"""
    now = clock.now()
    settings = crud.get_all_settings(db)
    status = {h["id"]: h for h in quota.todo_today(db, now, settings)["habits"]}
    items = quota.habit_items(db)
    rate7 = _habit_rates(db, items, 7, now.date())
    rate30 = _habit_rates(db, items, 30, now.date())
    out = []
    for it in items:
        wds = sorted(quota.weekday_set(it))
        st = status.get(it.id, {})
        out.append({
            "id": it.id,
            "title": it.title,
            "weekdays": wds,
            "times": {str(w): f"{it.start}〜{it.end}" for w in wds},
            "dueToday": it.id in status,
            "checkedToday": bool(st.get("checked", False)),
            "level": st.get("level", ""),
            "record_only": habit_options.is_record_only(settings, it),   # 記録だけ（F23）
            "minAction": it.min_action or "",
            "rate7": rate7[it.id],
            "rate30": rate30[it.id],
        })
    return out


@router.post("/api/habits")
def create_habit(body: HabitBody, db: Session = Depends(get_db)):
    """習慣を登録（todo_items kind=habit）。曜日を追加登録すると既存の習慣に曜日が足される"""
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="習慣の名前を入力してください")
    quota.check_habit_times(body.start, body.end)
    quota.upsert_habit(db, title, set(body.weekdays), body.start, body.end)
    gate.publish_gate(db)   # 今日の習慣が増えたら、すぐ制限に戻す
    db.commit()
    return {"ok": True, "added": len(body.weekdays)}


@router.delete("/api/habits/{title}")
def delete_habit(title: str, db: Session = Depends(get_db)):
    """習慣を名前で削除（達成記録も一緒に消える）。制限中は不可（解放条件が減るため。判定は todo_api と同じ）"""
    for it in db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_HABIT, models.TodoItem.title == title)
    ).scalars().all():
        quota.delete_item_by_id(db, it)
    # 古い DB に旧の時間割ブロック（category=習慣）が残っていれば一緒に消す
    # （通常は migrate.cleanup_legacy_todo で削除済み。残っていても消し残さないための念のため）
    for r in db.execute(
        select(models.ScheduleBlock)
        .where(models.ScheduleBlock.category == HABIT_CAT, models.ScheduleBlock.title == title)
    ).scalars().all():
        db.delete(r)
    gate.publish_gate(db)
    db.commit()
    return {"ok": True}


@router.put("/api/habits/min_action")
def set_habit_min_action(body: HabitMinActionBody, db: Session = Depends(get_db)):
    """習慣ごとの「5分だけ着手」の最小単位の文言を保存（todo_items.min_action）"""
    rows = db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_HABIT,
                                      models.TodoItem.title == body.title)
    ).scalars().all()
    if not rows:
        raise HTTPException(status_code=404, detail="習慣が見つかりません")
    for it in rows:
        it.min_action = body.text.strip()
    db.commit()
    return {"ok": True}


@router.get("/api/habits/history")
def habits_history(days: int = 14, db: Session = Depends(get_db)):
    """完了時刻の履歴：習慣ごとに「予定時刻 → 実際に完了した時刻（ずれ）」を返す"""
    days = max(1, min(days, 366))
    since = clock.shift_day(clock.today_str(), -(days - 1))
    items = {it.id: it for it in quota.habit_items(db)}
    out: dict[str, list] = {}
    for c in db.execute(
        select(models.TodoCompletion).where(models.TodoCompletion.date >= since)
        .order_by(models.TodoCompletion.date.desc())
    ).scalars().all():
        it = items.get(c.item_id)
        if it is None:
            continue
        plan = it.start or ""
        p, a = policy.parse_hm(plan), policy.parse_hm(c.at)
        diff = a - p if p is not None and a is not None else None
        out.setdefault(it.title, []).append(
            {"date": c.date, "at": c.at or "", "planned": plan, "diffMin": diff,
             "level": c.level or "full"})
    return out


@router.get("/api/habits/daily_rates")
def habits_daily_rates(days: int = 7, db: Session = Depends(get_db)):
    """直近days日間の「その日やる予定だった習慣のうち何個やったか」（完了割合の推移）。まとめて読む"""
    days = max(1, min(days, 366))
    today = clock.today()
    since = (today - timedelta(days=days - 1)).isoformat()
    comp_by_day = quota.completions_since(db, since)
    items = quota.habit_items(db)
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        ds = d.isoformat()
        due = [it for it in items if quota.habit_due_on(it, ds)]
        comp = comp_by_day.get(ds, {})
        done = sum(1 for h in due if comp.get(h.id) == "full")   # 着手（min）は数えない
        out.append({
            "date": ds,
            "label": clock.weekday_label(d),
            "due": len(due), "done": done,
            "rate": round(done / len(due) * 100) if due else None,
        })
    return out
