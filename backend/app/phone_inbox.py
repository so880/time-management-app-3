"""iPhone（スマホ用ページ・ショートカット）から Apps Script の受け取り箱に届いた記録の取り込み。

gcal_sync.phone_sync_once が Apps Script の phone_sync を呼び、返ってきた受け取り箱の配列をここに渡す。
記録の種類：勉強タイマー（type なし・study）／支出（money）／単発予定（event）／課題メモ（asg_note）／
習慣チェック（habit_done。参考の記録だけで、習慣は完了にしない）。

どこまで取り込んだか（同じ記録を二重に入れない・失敗したものを飛ばさない）：
- 1件ごとの印は ts（Apps Script がロックの中で付ける、増えていくだけの時刻）
- settings["phone_last_ts"]：これ以下の ts は全部片づいた
- settings["phone_done_ts"]：phone_last_ts より後で、取り込み済みの ts（前に失敗して待っている記録があるとき）
- 取り込みに失敗した記録は gcal_status.phone_failed に残し、次の回にやり直す。
  PHONE_MAX_TRIES 回失敗したら諦めて（gave_up）先へ進む（壊れた1件で後ろの記録がずっと止まらないように）

セキュリティ：スマホからの記録は、勉強時間（記録の合計）には入るが、習慣の完了・解放判定には使わない
（合言葉が漏れても制限を外せないように。習慣の完了は PC 側のタイマーだけ）。
"""
import logging
import threading
from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, crud, models, money_api, policy, sessions
from .services import assignments, pc_timers, quota
from .textnorm import similar, title_key

logger = logging.getLogger(__name__)

LAST_KEY = "phone_last_ts"
DONE_KEY = "phone_done_ts"
STATUS_KEY = "gcal_status"
PHONE_MAX_TRIES = 20         # 約30秒ごとの取り込みで、10分ほどやり直したら諦める
FAILED_KEEP = 10             # 状態に残す失敗の件数
EVENT_MAX_DAYS = 31          # 複数日の予定の長さの上限（入力ミス対策）
ASG_NOTE_DUE_DAYS = 7        # 課題メモで新しく作る項目の期限（何日後）

_lock = threading.Lock()


class ImportResult(NamedTuple):
    added: int
    failed: list   # [{ts, type, error, tries, at, gave_up?}]


# ---------- 1件ごとの取り込み ----------
def _import_money(db: Session, item: dict, ts: float, settings: dict) -> bool:
    """支出 → MoneyEntry（アプリで手入力したのと同じ形）"""
    try:
        amount = float(item.get("amount") or 0)
    except (TypeError, ValueError):
        return False
    if amount <= 0:
        return False
    cats = settings.get("money_categories") or ["その他"]
    category = str(item.get("category") or "").strip()
    if category not in cats:
        category = "その他" if "その他" in cats else cats[0]
    row = models.MoneyEntry(
        kind="spend", date=clock.norm_ymd(item.get("date"), datetime.fromtimestamp(ts).strftime("%Y-%m-%d")),
        amount=amount, category=category, detail=str(item.get("detail") or "").strip()[:100],
        created_at=clock.timestamp() * 1000, source="phone",
    )
    money_api.apply_judgement(db, row)
    db.add(row)
    return True


def _import_event(db: Session, item: dict, ts: float) -> bool:
    """単発予定 → LifeEvent。endDate があれば date〜endDate の毎日に同じ予定を作る（最長 EVENT_MAX_DAYS 日）"""
    title = str(item.get("title") or "").strip()[:100]
    if not title:
        return False
    date = clock.norm_ymd(item.get("date"), datetime.fromtimestamp(ts).strftime("%Y-%m-%d"))
    end_date = clock.norm_ymd(item.get("endDate"), date)
    if end_date < date:
        date, end_date = end_date, date
    start = policy.norm_hm(item.get("start")) or "00:00"
    end = policy.norm_hm(item.get("end")) or start
    category = str(item.get("category") or "予定").strip()[:30]
    for d in clock.iter_days(date, end_date)[:EVENT_MAX_DAYS]:
        db.add(models.LifeEvent(date=d, start=start, end=end, title=title, category=category))
    return True


def find_assignment(db: Session, title: str) -> models.Assignment | None:
    """課題メモの宛先：未完了の項目から、名前が同じもの → 似ているもの（textnorm.similar。短すぎる部分一致は数えない）。
    どちらも期限の近い順。見つからなければ None"""
    rows = db.execute(
        select(models.Assignment).where(models.Assignment.progress < 100)
        .order_by(models.Assignment.due_date, models.Assignment.id)
    ).scalars().all()
    key = title_key(title)
    exact = [a for a in rows if title_key(a.title) == key]
    if exact:
        return exact[0]
    return next((a for a in rows if similar(title, a.title)), None)


def _import_asg_note(db: Session, item: dict, ts: float) -> bool:
    """課題メモ・進捗の更新。名前で未完了の項目を探し、見つかればメモを時刻付きで追記（＋進捗）、
    無ければ新しい項目として作る（期限＝ASG_NOTE_DUE_DAYS 日後）"""
    title = str(item.get("title") or "").strip()
    if not title:
        return False
    note = str(item.get("note") or "").strip()
    progress = None
    p_raw = str(item.get("progress") or "").strip()
    if p_raw:
        try:
            progress = max(0, min(100, int(float(p_raw))))
        except (TypeError, ValueError):
            progress = None
    if not note and progress is None:
        return False  # 変更内容が何もない

    stamp = datetime.fromtimestamp(ts).strftime("%m/%d %H:%M")
    a = find_assignment(db, title)
    if a is not None:
        # Notion の項目のメモは Notion の要約から作る（次の取り込みで上書きされる）ので足さない。進捗（完了）は反映する
        if note and a.source != models.SOURCE_NOTION:
            a.note = (a.note + "\n" if (a.note or "").strip() else "") + f"[📱{stamp}] {note}"
        if progress is not None:
            assignments.set_progress(db, a, progress)
    else:
        due = (datetime.fromtimestamp(ts).date() + timedelta(days=ASG_NOTE_DUE_DAYS)).isoformat()
        db.add(models.Assignment(
            title=title[:200], due_date=due, progress=progress or 0,
            note=f"[📱{stamp}] {note}" if note else "",
            category="その他", focus=False, enabled=True, created=clock.now_str(),
        ))
    db.flush()
    return True


def _import_study(db: Session, item: dict, ts: float) -> bool:
    """勉強タイマーの記録。ほかの記録と同じ sessions.record_session で書く
    （1件 MAX_LOG_MINUTES＝8時間まで・0時をまたいだ計測は前日分と当日分に分ける。ts＝ストップした時刻）。

    習慣の自動完了はしない（習慣は PC のタイマーでだけ完了にする決まり。habit=False）。
    【依頼者の判断待ち】カテゴリは従来どおり「勉強」なので、今日の勉強時間（crud.study_minutes）に入り、
    ゲームの解放の勉強目標にも数えられる（本体は iPhone の計測を確かめられない）。数えるかどうかは依頼者が決める。
    決まるまでは従来の数え方を変えない"""
    try:
        minutes = int(item.get("minutes") or 0)
        task = str(item.get("task") or "勉強")[:100]
    except (TypeError, ValueError, AttributeError):
        return False
    if minutes <= 0:
        return False
    day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    if quota.strip_phone_prefix(task) in quota.gate_habit_titles(db, day):
        # 習慣のタイマーはスマホから始められない（2026-11-09 依頼者の決定 B）。勉強時間にも入れず、断った事実だけ残す
        crud.add_log(db, datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"), "メモ",
                     f"📱 習慣はスマホから計測できません（記録しませんでした）: {task}（{minutes}分）", "スマホ", 0)
        crud.merge_setting(db, STATUS_KEY, phone_refused={
            "at": clock.now().strftime("%Y-%m-%d %H:%M"), "task": task, "minutes": minutes,
            "reason": "習慣のタイマーはスマホから始められません（PC の前で始めてください）"})
        return True
    # PC で計測していた時間（小窓・集中モード・自動のタイマー・PC の記録）と重なった分は数えない（2026-12-01：
    # 同じ時間を二重に数えない。iPhone の開始そのものは Apps Script の側でしか断れない）
    minutes = sessions.clamp_minutes(minutes)
    start = ts - minutes * 60
    parts = pc_timers.subtract(start, ts, pc_timers.pc_intervals(db, start, ts))
    kept = int(round(sum(b - a for a, b in parts), 3) // 60)
    note = ""
    if kept < minutes:
        note = f"PC で計測していた {minutes - kept}分は数えません（同じ時間を二重に数えないため）"
    if kept <= 0:
        crud.add_log(db, datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"), "メモ",
                     f"📱 {task}（{minutes}分）は PC の計測と同じ時間だったので数えませんでした", "スマホ", 0, note=note)
        return True
    sessions.record_session(db, category="勉強", content=f"📱 {task}", minutes=kept, end_ts=ts,
                            bgm=sessions.PHONE_BGM, habit=False, note=note, intervals=parts)
    return True


def import_one(db: Session, item: dict, ts: float, settings: dict) -> bool:
    """受け取り箱の1件を取り込む。True＝取り込んだ／False＝取り込むものが無かった（形が足りない等。やり直さない）。
    失敗（例外）は呼び出し側がやり直しの対象にする"""
    typ = str(item.get("type") or "study")
    if typ == "money":
        return _import_money(db, item, ts, settings)
    if typ == "event":
        return _import_event(db, item, ts)
    if typ == "asg_note":
        return _import_asg_note(db, item, ts)
    if typ == "habit_done":
        # セキュリティ：スマホからの「習慣完了」は解放判定に使わない。受け取った事実だけ記録する
        title = str(item.get("title") or "").strip()
        crud.add_log(db, datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"), "メモ",
                     f"📱 習慣チェック（参考のみ）: {title}", "スマホ", 0)
        return bool(title)
    return _import_study(db, item, ts)


# ---------- 受け取り箱の取り込み ----------
def import_items(db: Session, arr) -> ImportResult:
    """受け取り箱の配列を取り込む（まだ片づいていない ts だけ）。30秒ごとの取り込みと画面の「今すぐ取り込む」が
    同時に動いても二重に入らないよう1本ずつ。commit まで行う"""
    if not isinstance(arr, list):
        return ImportResult(0, [])
    with _lock:
        db.commit()   # 前の取り込みが書いた phone_last_ts を確実に読むため、読み取り中のトランザクションを閉じる
        return _import_locked(db, arr)


def _ts_of(item) -> float | None:
    try:
        ts = float(item.get("ts") or 0)
    except (TypeError, ValueError, AttributeError):
        return None
    return ts if ts > 0 else None


def _import_locked(db: Session, arr: list) -> ImportResult:
    settings = crud.get_all_settings(db)
    last_ts = float(settings.get(LAST_KEY) or 0)
    done = {float(x) for x in (settings.get(DONE_KEY) or []) if isinstance(x, (int, float)) and float(x) > last_ts}
    status = settings.get(STATUS_KEY) or {}
    old_failed = [f for f in (status.get("phone_failed") or []) if isinstance(f, dict)]
    tries = {float(f.get("ts") or 0): int(f.get("tries") or 0) for f in old_failed if not f.get("gave_up")}

    pending = sorted(((ts, item) for item in arr if (ts := _ts_of(item)) is not None
                      and ts > last_ts and ts not in done), key=lambda x: x[0])
    added = 0
    failed, gave_up = [], []
    for ts, item in pending:
        try:
            with db.begin_nested():   # 1件ごとのセーブポイント：壊れた1件で全体を止めない
                if import_one(db, item, ts, settings):
                    added += 1
            done.add(ts)
        except Exception as e:
            logger.exception("iPhone の記録（ts=%s）を取り込めませんでした", ts)
            n = tries.get(ts, 0) + 1
            rec = {"ts": ts, "type": str(item.get("type") or "study")[:20] if isinstance(item, dict) else "?",
                   "error": f"{type(e).__name__}: {str(e)[:120]}", "tries": n, "at": clock.now_str()}
            if n >= PHONE_MAX_TRIES:
                rec["gave_up"] = True   # 諦めて先へ進む（状態に残すので画面で分かる）
                done.add(ts)
                gave_up.append(rec)
            else:
                failed.append(rec)

    # 前から順に片づいたところまで phone_last_ts を進める（失敗して待っている記録は越えない）
    new_last = last_ts
    for ts in sorted(done | {ts for ts, _ in pending}):
        if ts not in done:
            break
        new_last = ts
    left_done = sorted(t for t in done if t > new_last)
    if new_last != last_ts:
        crud.set_setting(db, LAST_KEY, new_last)
    if left_done != sorted(settings.get(DONE_KEY) or []):
        crud.set_setting(db, DONE_KEY, left_done)

    old_gave_up = [f for f in old_failed if f.get("gave_up")]
    failed_list = failed + (old_gave_up + gave_up)[-FAILED_KEEP:]
    changes = {}
    if failed_list != old_failed:
        changes["phone_failed"] = failed_list
    if added:
        changes.update(phone_imported=clock.now().strftime("%Y-%m-%d %H:%M"), phone_added=added)
    if changes:
        crud.merge_setting(db, STATUS_KEY, **changes)
    db.commit()
    return ImportResult(added, failed + gave_up)
