"""📋 やること（todo_items / todo_completions）の API。2026-09 の統合決定に基づく。

判定と規則（種類・完了記録・その日のノルマ・制限中の変更の拒否）は services/quota.py にある。
ここは画面とのやり取り（今日の一覧・チェック・必須の差し替え・「今日を始める」・習慣の時間帯・項目の編集）だけ。
変更のあとは services.gate.publish_gate で解放判定を書き直す（gate_today を最新にする。ワーカーが読む値。commit はここ）。

やることのデータはこのテーブルだけが正（settings のリストや habit_checks は廃止済み）。
新しいDBでは起動時に ensure_todo_migration() が既定のやることを1回だけ入れる。
"""
import logging
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, crud, life_assignments, models, notion_sync, policy, schemas
from .database import get_db
from .services import assignments, gate, habit_options, presence, quota

router = APIRouter()
logger = logging.getLogger(__name__)


# ---------- 初期データ（新しいDBのときだけ1回） ----------
# 既定の習慣（タイトル, 開始, 終了）。全曜日に登録される
DEFAULT_HABITS = [
    ("朝の運動", "07:00", "07:30"),
    ("読書", "21:00", "21:30"),
]
DEFAULT_MUST = [
    "今日いちばん大事なことを1つ終わらせる",
]
DEFAULT_PERIODIC = [  # every_days=0 は不定期（手動）
    ("部屋の掃除", 7),
    ("1週間のふりかえり", 7),
    ("持ち物の見直し", 0),
]


def ensure_todo_migration(db: Session, now: datetime | None = None) -> None:
    """todo_items が空の新しいDBに既定のやることを入れる（settings todo_v1_migrated で1回だけ）。
    起動時（main の lifespan）だけ呼ぶ。commit は呼び出し側。
    旧データからの取り込みは 2026-09 の統合時に済んでいるため、ここでは行わない"""
    if crud.get_setting(db, "todo_v1_migrated"):
        return
    now = now or clock.now()
    created, today = clock.now_str(now), clock.today_str(now)
    sort = 0
    for title in DEFAULT_MUST:
        sort += 1
        db.add(models.TodoItem(kind=models.KIND_MUST, title=title, date=today, enabled=True,
                               created=created, sort=sort))
    for title, start, end in DEFAULT_HABITS:
        sort += 1
        db.add(models.TodoItem(kind=models.KIND_HABIT, title=title, weekdays="0,1,2,3,4,5,6",
                               start=start, end=end, enabled=True, created=created, sort=sort))
    for title, every in DEFAULT_PERIODIC:
        sort += 1
        db.add(models.TodoItem(kind=models.KIND_PERIODIC, title=title, every_days=every,
                               enabled=True, created=created, sort=sort))
    crud.set_setting(db, "todo_v1_migrated", True)


# ---------- API ----------
# Notion の1日1回の取り込みは止めた（2026-12-03 依頼者の決定 6。やること・予定はシートが唯一の正。Notion のデータは消さない）
@router.get("/api/todo/today")
def get_today(db: Session = Depends(get_db)):
    return quota.todo_today(db)


class CheckBody(BaseModel):
    item_id: int
    done: bool = True
    level: schemas.Level = "full"


@router.post("/api/todo/check")
def check_item(body: CheckBody, db: Session = Depends(get_db)):
    """完了記録（done=False で取り消し）。既にあれば着手→通常完了に格上げ。
    必須はその必須の日付で記録する（過去の日の必須を今日の日付で完了にしない）"""
    item = db.get(models.TodoItem, body.item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="やることが見つかりません")
    if item.kind == models.KIND_HABIT and body.done:
        if not habit_options.is_record_only(db, item):
            # 習慣はチェックでは完了にならない：時間帯の長さ以上タイマーで計測したときだけ自動完了
            # （「記録だけ」の習慣は解放条件に入らないので自己申告のチェックを許す。F23）
            raise HTTPException(status_code=423,
                                detail="習慣はチェックでは完了になりません。小窓か「選んで始める」でタイマーを回し、"
                                       "時間帯の長さ以上やると自動で完了します")
    day = (item.date or clock.today_str()) if item.kind == models.KIND_MUST else clock.today_str()
    if body.done:
        quota.mark_done(db, item.id, day, body.level)
    else:
        row = quota.completion(db, item.id, day)
        if row is not None:
            db.delete(row)
    # 格上げ元のルーレット項目があれば進捗も連動（完了=100%／取り消し=0%に戻す）
    if item.kind == models.KIND_MUST and item.asg_id:
        asg = db.get(models.Assignment, item.asg_id)
        if asg is not None:
            assignments.set_progress(db, asg, 100 if body.done else 0)
    gate.publish_gate(db)
    db.commit()
    return quota.todo_today(db)


@router.post("/api/todo/must/replace")
def replace_must(text: str = Body(..., media_type="text/plain"), db: Session = Depends(get_db)):
    """今日の必須を丸ごと差し替える。本文はプレーンテキスト（1行1件、先頭に記号なし）。

    当日の must を全削除→再登録。同じタイトルの当日完了記録は引き継ぐ。
    制限中は、まだ終わっていない必須を消すことはできない（「今日を始める」の前でも同じ）。
    """
    titles = []
    for line in text.splitlines():
        s = line.strip()
        if s and s not in titles:
            titles.append(s)
    quota.replace_must_titles(db, titles)
    gate.publish_gate(db)
    db.commit()
    return quota.todo_today(db)


# ---------- 起動時の「今日の必須」入力画面 ----------
DAY_SETUP_KEY = "day_setup_date"   # 「今日を始める」を押した日（YYYY-MM-DD）
CARRY_OVER_DAYS = 14                # 未完了の必須をさかのぼる日数
PROMOTE_DAYS = 1                    # 締切が「今日＋この日数」以内（期限切れ含む）→ 必須に格上げ（固定）


def _setting_str(db: Session, key: str) -> str:
    """settings の1キーを文字列で（文字列でなければ ""）"""
    v = crud.get_setting(db, key, "")
    return v if isinstance(v, str) else ""


def promote_limit(today: str) -> str:
    """この日付以前の締切は必須に格上げ（今日・明日・期限切れ）"""
    return clock.shift_day(today, PROMOTE_DAYS)


def _must_row(it: models.TodoItem, source: str, today: str) -> dict:
    due = it.due_date or ""
    return {"key": f"m{it.id}", "source": source, "title": it.title, "tag": it.tag or "",
            "due": due, "asg_id": it.asg_id, "must": True,
            "forced": bool(due and due <= promote_limit(today)),
            "from_date": it.date or ""}


def carry_over_rows(db: Session, today: str) -> list[dict]:
    """昨日までの未完了（必須＋期限つきルーレット項目）を行にして返す。
    今日の必須に同じ内容（asg_id か タイトル）があるものは除く"""
    since = clock.shift_day(today, -CARRY_OVER_DAYS)
    today_items = quota.must_items_for_date(db, today)
    today_titles = {m.title for m in today_items}
    today_asg = {m.asg_id for m in today_items if m.asg_id}
    rows: list[dict] = []
    seen_titles: set = set()

    # 1) 過去の必須（未完了）。新しい日付順
    items = db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_MUST,
                                      models.TodoItem.enabled == True,  # noqa: E712
                                      models.TodoItem.date >= since,
                                      models.TodoItem.date < today)
        .order_by(models.TodoItem.date.desc(), models.TodoItem.sort, models.TodoItem.id)
    ).scalars().all()
    done_ids = {
        c.item_id for c in db.execute(
            select(models.TodoCompletion).where(models.TodoCompletion.date >= since)
        ).scalars().all()
    }
    # 同じタイトルの必須が「その日以降のどこかで」完了していれば、もう終わったものとして出さない。
    # （必須は毎日作り直すので、繰り越した先の日で完了しても、元の日の行は未完了のまま残るため）
    last_done_by_title: dict[str, str] = {}
    for c, it2 in db.execute(
        select(models.TodoCompletion, models.TodoItem)
        .join(models.TodoItem, models.TodoItem.id == models.TodoCompletion.item_id)
        .where(models.TodoItem.kind == models.KIND_MUST, models.TodoCompletion.date >= since)
    ).all():
        if c.date > last_done_by_title.get(it2.title, ""):
            last_done_by_title[it2.title] = c.date
    for it in items:
        if it.id in done_ids or it.title in today_titles or it.title in seen_titles:
            continue
        if last_done_by_title.get(it.title, "") >= (it.date or ""):
            continue
        if it.asg_id and it.asg_id in today_asg:
            continue
        seen_titles.add(it.title)
        rows.append(_must_row(it, "past_must", today))

    # 2) 期限つきで未完了のルーレット項目（期限切れ含む・期限順）
    covered_asg = today_asg | {r["asg_id"] for r in rows if r.get("asg_id")}
    for a in life_assignments.due_items(db):
        if not a.enabled or a.id in covered_asg or a.title in today_titles or a.title in seen_titles:
            continue
        seen_titles.add(a.title)
        forced = a.due_date <= promote_limit(today)
        rows.append({"key": f"a{a.id}", "source": "asg", "title": a.title,
                     "tag": a.category or "その他", "due": a.due_date, "asg_id": a.id,
                     "must": forced, "forced": forced, "from_date": "",
                     "notion": life_assignments.is_notion(a)})   # Notion の項目（名前・期限・タグは Notion が元。画面では変えない）
    # 締切が近い順（期限なしは後ろ）→ 必須優先
    rows.sort(key=lambda r: (not r["forced"], r["due"] or "9999-99-99", not r["must"]))
    return rows


def work_today_rows(db: Session, today: str) -> list[dict]:
    """Notion の「やること」のうち、作業予定（期間）に今日が入っているもの（読むだけ。起動画面で必須に入れるか選ぶ）。
    対応するルーレット項目（source="notion"・未完了・有効）があるものだけ。asg_id で必須に入れる（名前・期限は Notion が元）"""
    events = [e for e in notion_sync.notion_events_for(db, today) if e["origin"] == "work"]
    if not events:
        return []
    page_ids = {e["pageId"] for e in events if e["pageId"]}
    asgs = {a.external_id: a for a in db.execute(
        select(models.Assignment).where(models.Assignment.external_id.in_(page_ids),
                                        models.Assignment.source == models.SOURCE_NOTION)
    ).scalars().all()}
    out: list[dict] = []
    seen: set = set()
    for e in events:
        a = asgs.get(e["pageId"])
        if a is None or not a.enabled or a.progress >= 100 or a.id in seen:
            continue
        seen.add(a.id)
        due = a.due_date or ""
        out.append({"asg_id": a.id, "title": a.title, "tag": a.category or "その他", "due": due,
                    "forced": bool(due and due <= promote_limit(today)),
                    "plan_start": e["date"], "plan_end": e["endDate"],
                    "start": e["start"], "end": e["end"], "allday": bool(e["allday"])})
    return out


def day_setup_state(db: Session) -> dict:
    now = clock.now()
    t = clock.today_str(now)
    data = quota.todo_today(db, now)
    today_rows = [_must_row(it, "today", t) for it in quota.must_items_for_date(db, t)]
    carry = carry_over_rows(db, t)
    return {
        "date": t,
        "tomorrow": promote_limit(t),
        "done": _setting_str(db, DAY_SETUP_KEY) == t,
        "tags": [{"name": x, "icon": life_assignments.TAG_ICON.get(x, "🏷")} for x in life_assignments.all_tags(db)],
        # 入力画面の初期行：昨日までの未完了（締切が近い順）→ 今日すでに登録済みの必須
        "rows": carry + today_rows,
        "carry_count": len(carry),
        # Notion の作業予定に今日が入っているやること：Notion の取り込みを止めたので空（2026-12-03。古い画面のために欄は残す）。
        # 起動時の画面の「今日やる分（自動）」はシートの写し（GET /api/sheet/view）から出す
        "work_today": [],
        "habits": data["habits"],
        "periodic": data["periodic"],
    }


class SetupRow(BaseModel):
    title: str
    tag: str = ""
    due: schemas.OptDateStr = ""   # "YYYY-MM-DD" か空
    must: bool = True              # 今日の必須に入れる（締切が近いものは True に固定される）
    asg_id: int | None = None


class DaySetupBody(BaseModel):
    rows: list[SetupRow] = []
    done: list[str] = []     # 起動画面で「✓ 終わった」を押した繰り越し行の key（"m12"＝必須 / "a5"＝ルーレット項目）


def mark_carried_done(db: Session, keys: list[str]) -> int:
    """繰り越し行を「もう終わった」にする。必須は元の日付で完了記録、ルーレット項目は進捗100%。
    commit は呼び出し側。戻り値＝処理した件数"""
    n = 0
    for key in keys:
        key = str(key or "")
        if len(key) < 2 or not key[1:].isdigit():
            continue
        rid = int(key[1:])
        if key[0] == "m":
            it = db.get(models.TodoItem, rid)
            if it is None or it.kind != models.KIND_MUST:
                continue
            quota.mark_done(db, it.id, it.date or clock.today_str(), "full")
            if it.asg_id:
                asg = db.get(models.Assignment, it.asg_id)
                if asg is not None and asg.due_date:
                    assignments.set_progress(db, asg, 100)
            n += 1
        elif key[0] == "a":
            asg = db.get(models.Assignment, rid)
            if asg is not None:
                assignments.set_progress(db, asg, 100)
                n += 1
    return n


def apply_day_setup(db: Session, rows: list[SetupRow], initial: bool = False) -> dict:
    """行の内容を反映：締切が近いもの／必須チェックのものは今日の必須へ、
    締切つきはルーレット項目（作成/更新）へ。空でも可。commit は呼び出し側。
    initial=True はその日の最初の「今日を始める」（今日の必須の削除の確認をしない）"""
    now = clock.now()
    t = clock.today_str(now)
    limit = promote_limit(t)
    created = clock.now_str(now)
    must_rows: list[dict] = []
    new_tags: list[str] = []
    n_asg = 0
    seen: set = set()
    for r in rows:
        title = r.title.strip()
        if not title or title in seen:
            continue
        seen.add(title)
        tag = r.tag.strip()
        due = r.due
        if tag:
            new_tags.append(tag)
        asg = db.get(models.Assignment, r.asg_id) if r.asg_id else None
        if asg is not None and life_assignments.is_notion(asg):
            # Notion の項目：名前・期限・タグは Notion が元なので書き換えない（必須に入れるかだけ決める）
            n_asg += 1 if asg.due_date else 0
        elif due:
            # 締切つき → ルーレット項目として持つ（既存があれば更新、無ければ作成）
            if asg is None:
                asg = models.Assignment(title=title, due_date=due, progress=0, note="",
                                        category=tag or "その他", focus=False, enabled=True,
                                        created=created)
                db.add(asg)
                db.flush()
            else:
                asg.title = title
                asg.due_date = due
                if tag:
                    asg.category = tag
            n_asg += 1
        elif asg is not None:
            # 締切を消した → ルーレット項目は期限なしに戻す
            asg.title = title
            asg.due_date = ""
            if tag:
                asg.category = tag
        is_must = bool(r.must) or bool(due and due <= limit)
        if is_must:
            must_rows.append({"title": title, "tag": tag or (asg.category if asg else ""),
                              "due_date": due, "asg_id": asg.id if asg else None})
    life_assignments.register_tags(db, new_tags)
    quota.replace_must_rows(db, must_rows, initial=initial)
    crud.set_setting(db, DAY_SETUP_KEY, t)
    return {"must": len(must_rows), "roulette": n_asg}


@router.get("/api/todo/day_setup")
def get_day_setup(db: Session = Depends(get_db)):
    """その日に初めて開いたときの入力画面用。done=True なら画面は出さない"""
    return day_setup_state(db)


@router.post("/api/todo/day_setup")
def confirm_day_setup(body: DaySetupBody, db: Session = Depends(get_db)):
    """「今日を始める」：行の内容を反映して今日を確定する。空でも可。
    その日の最初の確定だけは、まだ終わっていない今日の必須を入れ替えられる（2回目からは制限中は 423）"""
    initial = _setting_str(db, DAY_SETUP_KEY) != clock.today_str()
    n_done = mark_carried_done(db, body.done)
    result = apply_day_setup(db, body.rows, initial=initial)
    result["done"] = n_done
    gate.publish_gate(db)
    db.commit()
    out = day_setup_state(db)
    out["result"] = result
    return out


# ---------- いまが習慣の時間帯か（ホームの全画面ロック用） ----------
def current_habit(db: Session, now: datetime | None = None) -> dict:
    """今の時刻が今日の習慣の時間帯に入っていて、その習慣が未完了なら返す（完了済みなら None）。
    複数重なるときは開始が早いもの。日またぎ（23:00〜01:00）にも対応"""
    now = now or clock.now()
    t = clock.today_str(now)
    hm = clock.hm(now)
    # 面接などの特例の時間帯は全画面ロックを出さない（支障を出さないため）
    if gate.current_exemption(db, now):
        return {"date": t, "now": hm, "habit": None, "exempt": True}
    settings = crud.get_all_settings(db)
    data = quota.todo_today(db, now, settings)
    hits = []
    for h in data["habits"]:
        if h["done"] or h.get("record_only"):
            continue   # 記録だけの習慣は全画面ロックを出さない（F23）
        start, end = policy.norm_hm(h["start"]), policy.norm_hm(h["end"])
        if start and end and policy.in_window(hm, start, end):   # 日またぎ（23:00〜01:00）にも対応
            hits.append(h)
    if not hits:
        return {"date": t, "now": hm, "habit": None}
    hits.sort(key=lambda x: x["start"])
    h = hits[0]
    item = db.get(models.TodoItem, h["id"])
    out = {"date": t, "now": hm, "habit": h,
           "minutes": h["need_minutes"],                     # タイマーで完了に必要な分数
           "window_minutes": quota.habit_duration_minutes(item)}   # 時間帯の長さ
    # 📷 画角外の習慣か／在席で数える習慣なら、いまの在席の確かめの様子も返す（ロック画面の表示用。2026-11-10）
    opt = habit_options.habit_option(settings, item, t)
    out["off_camera"] = bool(opt.get("off_camera"))
    out["timer_only"] = bool(opt.get("timer_only"))
    if not out["timer_only"] and presence.enabled_on(settings, t):
        out["presence"] = presence.status_now(db, settings=settings)
    return out


@router.get("/api/todo/current_habit")
def get_current_habit(db: Session = Depends(get_db)):
    """いま取り組むべき習慣（時間帯内・未完了）。無ければ habit=None"""
    return current_habit(db)


class ItemBody(BaseModel):
    kind: Literal["must", "habit", "periodic"]
    title: str = Field(min_length=1)
    weekdays: list[schemas.Weekday] | None = None   # habit
    start: schemas.OptHHMM = ""                     # habit（空＝時間帯なし）
    end: schemas.OptHHMM = ""                       # habit
    every_days: int | None = Field(None, ge=0)      # periodic
    min_action: str = ""                            # habit
    enabled: bool = True


def _validate(body: ItemBody) -> None:
    if not body.title.strip():
        raise HTTPException(status_code=422, detail="タイトルを入力してください")
    if body.kind == models.KIND_HABIT:
        if not body.weekdays:
            raise HTTPException(status_code=422, detail="習慣は曜日を1つ以上選んでください")
        quota.check_habit_times(body.start, body.end)


def _item_fields(body: ItemBody) -> dict:
    """画面から来た内容 → todo_items の列（種類に関係のない列は空にする）"""
    habit = body.kind == models.KIND_HABIT
    return {
        "kind": body.kind, "title": body.title.strip(),
        "weekdays": quota.join_weekdays(body.weekdays or []) or None,
        "start": body.start if habit else "", "end": body.end if habit else "",
        "every_days": int(body.every_days or 0) if body.kind == models.KIND_PERIODIC else None,
        "min_action": body.min_action.strip(), "enabled": body.enabled,
    }


@router.get("/api/todo/items")
def list_items(db: Session = Depends(get_db)):
    rows = db.execute(select(models.TodoItem).order_by(models.TodoItem.kind, models.TodoItem.sort,
                                                       models.TodoItem.id)).scalars().all()
    return [{"id": r.id, "kind": r.kind, "title": r.title, "date": r.date,
             "weekdays": sorted(quota.weekday_set(r)), "start": r.start, "end": r.end,
             "everyDays": r.every_days, "minAction": r.min_action or "", "enabled": r.enabled,
             "created": r.created} for r in rows]


def _deny_name_conflict(db: Session, body: ItemBody, item: models.TodoItem | None = None) -> None:
    """同じ名前のやることを作らない（2026-12-01 点検：同じ計測の分で習慣を2つ完了にできた）。制限中かどうかに関わらず 409。
    名前の変更（名前・種類が変わる・有効に戻す）のときだけ調べる（古いデータに同じ名前があっても、ほかの変更はできる）。
    習慣の名前を、今日すでに記録のある名前に変える・その名前で新しく作るのも断る（ほかの名前の記録を、この習慣に数えさせない）"""
    title = body.title.strip()
    if item is not None:
        same_name = quota.name_key(item.title) == quota.name_key(title)
        if same_name and item.kind == body.kind and (item.enabled or not body.enabled):
            return
    must_date = (item.date if item is not None and item.kind == models.KIND_MUST else None) or clock.today_str()
    why = quota.title_conflict(db, title, body.kind, item_id=item.id if item is not None else None,
                               must_date=must_date if body.kind == models.KIND_MUST else None)
    if why:
        raise HTTPException(status_code=409, detail=why)
    if body.kind != models.KIND_HABIT or not quota.habit_logs_named(db, title):
        return
    if item is None:
        # 新しく作る：作った時点で今日の記録で完了になってしまう（2026-12-03 依頼者の承認）。見るのは今日の記録だけ
        raise HTTPException(status_code=409, detail=f"今日すでに「{title}」の記録があります。今日記録のある名前では習慣を"
                                                    "新しく作れません（作った時点で今日の記録で完了になってしまうため）。"
                                                    "別の名前にするか、明日作ってください")
    if item.kind != models.KIND_HABIT or quota.name_key(item.title) != quota.name_key(title):
        raise HTTPException(status_code=409, detail=f"今日すでに「{title}」の記録があります。習慣を今日記録のある名前には"
                                                    "変えられません（ほかの計測の分がこの習慣に数えられてしまうため）。別の名前にしてください")


@router.post("/api/todo/items")
def create_item(body: ItemBody, db: Session = Depends(get_db)):
    _validate(body)
    _deny_name_conflict(db, body)
    now = clock.now()
    item = models.TodoItem(
        **_item_fields(body),
        date=clock.today_str(now) if body.kind == models.KIND_MUST else None,
        created=clock.now_str(now))
    db.add(item)
    gate.publish_gate(db)   # 必須・習慣が増えたら、すぐ制限に戻す
    db.commit()
    return {"ok": True, "id": item.id}


@router.put("/api/todo/items/{item_id}")
def update_item(item_id: int, body: ItemBody, db: Session = Depends(get_db)):
    _validate(body)
    item = db.get(models.TodoItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="やることが見つかりません")
    _deny_weakening_update(db, item, body)
    _deny_name_conflict(db, body, item)
    old_title = item.title
    for key, value in _item_fields(body).items():
        setattr(item, key, value)
    # 習慣の名前を変えた：今日の古い名前の記録・計測中の小窓の記録も新しい名前で数える（2026-12-01）
    quota.note_habit_rename(db, item, old_title, item.title)
    gate.publish_gate(db)
    db.commit()
    return {"ok": True}


def _deny_weakening_update(db: Session, item, body) -> None:
    """制限中の更新のうち、解放条件を減らすもの（無効化・種類の変更・曜日を減らす・時間帯を短くする）を拒否。
    時間帯の長さは policy.span_minutes（習慣の規定時間 quota.habit_duration_minutes と同じ数え方）で比べる"""
    if not quota.counts_for_gate(db, item):
        return
    weak = []
    if body.kind != item.kind:
        weak.append("種類を変えること")
    if item.enabled and not body.enabled:
        weak.append("無効にすること")
    if item.kind == models.KIND_HABIT and body.kind == models.KIND_HABIT:
        if quota.weekday_set(item) - {int(w) for w in (body.weekdays or [])}:
            weak.append("曜日を減らすこと")
        if quota.habit_duration_minutes(body) < quota.habit_duration_minutes(item):
            weak.append("時間帯を短くすること")
    if weak:
        quota.deny_if_locked(db, "／".join(weak))


@router.delete("/api/todo/items/{item_id}")
def delete_item(item_id: int, db: Session = Depends(get_db)):
    item = db.get(models.TodoItem, item_id)
    if item is not None:
        quota.delete_item_by_id(db, item)
        gate.publish_gate(db)
        db.commit()
    return {"ok": True}
