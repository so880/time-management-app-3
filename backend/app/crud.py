"""DB読み書き関数（CRUD層）。

settings（key/JSON）・daily_state・activity_log など、複数のモジュールが共通で使う
読み書きをここにまとめている。各機能のモジュール（todo_api・life_api など）は、
自分のテーブルについては db.execute / db.get で直接読み書きする（SQLAlchemy の標準の書き方）。

トランザクションの決まり：ここの関数は commit しない（add / flush まで）。commit は API の関数の最後で1回だけ
（途中で失敗したら全部取り消される）。裏で動く同期・取り込みの「進み具合」の記録（merge_setting）も、
呼び出し側が自分で commit する（gcal_sync・mail_import の _record_status）。
"""
import json
import logging
from typing import Any
from datetime import date, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import clock, models
from .config import DEFAULT_STUDY_TARGET_MIN

logger = logging.getLogger(__name__)


# ---------- settings ----------
# 値が読めない（壊れた JSON の）行の扱い：ログに残して、その行は無いものとして扱う（既定値が使われる）。
# ただし「無い」と制限が弱まるキーは、制限する側の値を使う（2026-11-08）：
#   gate_today     … 空＝古い判定（ワーカーは制限する。本体は次の判定で書き直す）
#   day_setup_date … 今日＝「今日を始める」は済み（未完了の必須を消すには、ノルマの完了が必要）
FAIL_SAFE_ON_CORRUPT = {
    "gate_today": lambda: {},
    "day_setup_date": lambda: clock.today_str(),
}
_MISSING = object()


def _load_value(key: str, raw):
    """1行の値を読む。読めなければ制限する側の値（FAIL_SAFE_ON_CORRUPT）か _MISSING"""
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        logger.error("設定 %s の値が壊れていて読めません（%s）", key,
                     "制限する側の値を使います" if key in FAIL_SAFE_ON_CORRUPT else "無いものとして扱います")
        safe = FAIL_SAFE_ON_CORRUPT.get(key)
        return safe() if safe else _MISSING


def get_all_settings(db: Session) -> dict:
    """settings テーブル全行を dict にして返す（値はJSON文字列→Pythonの値に戻す。壊れた行は _load_value の決まり）"""
    rows = db.execute(select(models.Setting)).scalars().all()
    out = {}
    for row in rows:
        v = _load_value(row.key, row.value)
        if v is not _MISSING:
            out[row.key] = v
    return out


def set_setting(db: Session, key: str, value) -> None:
    """1キーぶんの設定を保存（あれば更新、なければ追加。commit は呼び出し側）"""
    text = json.dumps(value, ensure_ascii=False)
    row = db.get(models.Setting, key)
    if row is None:
        db.add(models.Setting(key=key, value=text))
        db.flush()   # 同じ要求の中でもう一度同じキーを書いても、追加済みの行を見つけられるように（重複 INSERT 防止）
    else:
        row.value = text


def get_setting(db: Session, key: str, default=None) -> Any:
    """1キーぶんの設定（JSON文字列→Pythonの値）。なければ default"""
    row = db.get(models.Setting, key)
    if row is None:
        return default
    v = _load_value(key, row.value)
    return default if v is _MISSING else v


def merge_setting(db: Session, key: str, **changes) -> dict:
    """dict の設定（gcal_status・mail_status・notion_status などの状態の記録）に changes を上書きして保存する
    （commit は呼び出し側）。保存後の dict を返す"""
    value = get_setting(db, key) or {}
    if not isinstance(value, dict):
        value = {}
    value.update(changes)
    set_setting(db, key, value)
    return value


def ensure_defaults(db: Session, defaults) -> bool:
    """設定のキーが無ければ初期値で作る（あるキーは変えない）。defaults は {キー: 初期値} か (キー, 初期値) の並び。
    1つでも作ったら True（commit は呼び出し側）"""
    items = defaults.items() if isinstance(defaults, dict) else defaults
    existing = get_all_settings(db)
    changed = False
    for key, value in items:
        if key not in existing:
            set_setting(db, key, value)
            changed = True
    return changed


def settings_is_empty(db: Session) -> bool:
    """settings テーブルが空かどうか（初回起動判定）"""
    first = db.execute(select(models.Setting).limit(1)).scalars().first()
    return first is None


# ---------- activity_log ----------
def add_log(db: Session, date_str: str, category: str, content: str,
            bgm: str = "", minutes: int = 0, done_text: str = "",
            progress: str = "", focus: str = "", satisfaction: str = "",
            note: str = "", credited_minutes: int | None = None) -> models.ActivityLog:
    """履歴を1行追加して、その行を返す（commit は呼び出し側）。
    credited_minutes：習慣・勉強目標に数える分（カメラで席にいた分。sessions.record_session が渡す）"""
    row = models.ActivityLog(
        date=date_str, category=category, content=content, bgm=bgm,
        minutes=minutes, done_text=done_text, progress=progress,
        focus=focus, satisfaction=satisfaction, note=note, credited_minutes=credited_minutes,
    )
    db.add(row)
    return row


def split_minutes_by_day(end_ts: float, minutes: int) -> list[tuple[str, int, str]]:
    """計測が日付をまたいだとき、日ごとに分ける。

    end_ts（終了時刻の epoch 秒）から minutes 分さかのぼった区間を、0時で区切って
    [(履歴の日時 "YYYY-MM-DD HH:MM:SS", その日の分数, その日 "YYYY-MM-DD"), ...] で返す（古い日が先）。
    履歴の日時は「その区間の終わり」（前日分は 23:59:59）。日付をまたがなければ1件だけ。
    """
    minutes = max(0, int(minutes))
    end = datetime.fromtimestamp(end_ts)
    if minutes == 0:
        return [(end.strftime("%Y-%m-%d %H:%M:%S"), 0, end.date().isoformat())]
    start = end - timedelta(minutes=minutes)
    parts: list[tuple[str, int, str]] = []
    cur = start
    left = minutes
    while cur.date() < end.date():
        midnight = datetime.combine(cur.date() + timedelta(days=1), datetime.min.time())
        m = min(left, int((midnight - cur).total_seconds() // 60))
        if m > 0:
            last_sec = midnight - timedelta(seconds=1)
            parts.append((last_sec.strftime("%Y-%m-%d %H:%M:%S"), m, cur.date().isoformat()))
            left -= m
        cur = midnight
    parts.append((end.strftime("%Y-%m-%d %H:%M:%S"), left, end.date().isoformat()))
    return [p for p in parts if p[1] > 0] or [parts[-1]]


def delete_all_logs(db: Session) -> None:
    """履歴を全削除（全データリセット用。commit は呼び出し側）"""
    for row in db.execute(select(models.ActivityLog)).scalars().all():
        db.delete(row)


def get_logs(db: Session) -> list[dict]:
    """履歴全件を、既存CSVと同じ日本語キーの dict のリストで返す"""
    rows = db.execute(
        select(models.ActivityLog).order_by(models.ActivityLog.id)
    ).scalars().all()
    return [
        {
            "日付": r.date, "カテゴリ": r.category, "内容": r.content,
            "BGM": r.bgm, "経過時間(分)": r.minutes,
            # 数える分（席にいた時間。この列を足す前の記録は経過時間のまま）。ホームの週の棒・連続日数が使う
            "数える分": r.minutes if r.credited_minutes is None else r.credited_minutes,
            "やったこと": r.done_text, "進捗度合い": r.progress,
            "集中度": r.focus, "満足度": r.satisfaction, "メモ": r.note,
        }
        for r in rows
    ]


# ---------- daily_state ----------
# JSONとして保存している列（読むときに Python の値へ戻す）
_STATE_JSON_FIELDS = ("current_task", "pending_review", "sos_task", "rolled_options")

# 日付が変わったときにリセットするキーと初期値（get_or_create_state が書き、state_view が読むときに当てはめる）
_DATE_RESET_VALUES = {
    "target_locked": False,
    "target_value": DEFAULT_STUDY_TARGET_MIN,
    "last_was_refresh": False,
    "force_study_only": False,
}


def _dump_json(value) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False)


def _load_json(text: str | None):
    return None if text is None else json.loads(text)


def get_or_create_state(db: Session, now: datetime | None = None) -> models.DailyState:
    """id=1 の状態行を取得（無ければ今日の初期値で作成）し、日付またぎリセット
    （目標・抽選の状態を今日の初期値に戻す。page・current_task 等は保持）を適用して返す。
    書き込む API だけが使う（commit は呼び出し側）。読むだけの API は state_view を使う"""
    today = clock.today_str(now)
    row = db.get(models.DailyState, 1)
    if row is None:
        row = models.DailyState(id=1, target_date=today)
        db.add(row)
        db.flush()
        return row
    if row.target_date != today:
        for key, value in _DATE_RESET_VALUES.items():
            setattr(row, key, value)
        row.rolled_options = None  # 前日の抽選結果は持ち越さない
        row.target_date = today
    return row


def state_view(db: Session, now: datetime | None = None) -> dict:
    """今日の状態を画面に返す形で（読むだけ。DB に書かない）。
    行が無い・日付が古いときは、get_or_create_state が書くのと同じ「今日の初期値」を当てはめて返す"""
    today = clock.today_str(now)
    row = db.get(models.DailyState, 1)
    if row is None:
        out = {"page": "dashboard", "current_task": None, "start_time": None, "mock_exam_done": False,
               "pending_review": None, "sos_task": None,
               "study_time_total": study_minutes(db, today), "study_measured_total": study_measured_minutes(db, today),
               "refresh_time_total": refresh_minutes(db, today)}
    else:
        out = state_to_dict(row, db, today)
    if row is None or row.target_date != today:
        out.update(_DATE_RESET_VALUES, target_date=today, rolled_options=None)
    return out


def focus_view(db: Session) -> dict:
    """アプリの集中モードの様子だけ {"page", "current_task", "start_time"}（状態の行を1回読むだけ。今日の勉強時間などは数えない）。
    1秒ごと・5秒ごとの見張り（スマホへの PC の様子・自動のタイマー）が使う（state_view は記録を数えるので重い。2026-12-01）"""
    row = db.get(models.DailyState, 1)
    if row is None:
        return {"page": "dashboard", "current_task": None, "start_time": None}
    return {"page": row.page, "current_task": _load_json(row.current_task), "start_time": row.start_time}


# ---------- 今日の勉強時間・気分転換時間（activity_log の合計が唯一の元データ。2026-11-06） ----------
# 以前は daily_state に足し込んでいたが、加算する場所が5か所あり扱いがずれていたため、記録から毎回数える。
# 勉強に数えるカテゴリ：「勉強」を含むもの（勉強・勉強(短縮修了)）と「中断」（集中切れまでの時間。従来どおり）
STUDY_CATEGORIES_LIKE = ("%勉強%",)
STUDY_CATEGORIES_EXACT = ("中断",)
REFRESH_CATEGORIES_LIKE = ("%気分転換%",)


def is_study_category(category: str) -> bool:
    """そのカテゴリを勉強時間に数えるか（Python 側で1件ずつ判定するとき用。SQL の条件と同じ）"""
    c = category or ""
    return any(x.strip("%") in c for x in STUDY_CATEGORIES_LIKE) or c in STUDY_CATEGORIES_EXACT


def is_refresh_category(category: str) -> bool:
    """そのカテゴリを気分転換の時間に数えるか（SQL の条件 REFRESH_CATEGORIES_LIKE と同じ）"""
    c = category or ""
    return any(x.strip("%") in c for x in REFRESH_CATEGORIES_LIKE)


def counted_minutes_col():
    """習慣・勉強目標に数える分の列（credited_minutes。この列を足す前の記録は minutes をそのまま。2026-11-10）"""
    return func.coalesce(models.ActivityLog.credited_minutes, models.ActivityLog.minutes)


def _minutes_by_day(db: Session, start: str, end: str, like: tuple, exact: tuple = (),
                    credited: bool = False) -> dict[str, int]:
    """start〜end（両端を含む "YYYY-MM-DD"）の日ごとの合計分数 {日付: 分}。
    credited=True なら、カメラで席にいた分（数える分）の合計"""
    nxt = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
    day = func.substr(models.ActivityLog.date, 1, 10)
    cond = [models.ActivityLog.category.like(x) for x in like] + \
           [models.ActivityLog.category == x for x in exact]
    rows = db.execute(
        select(day, func.sum(counted_minutes_col() if credited else models.ActivityLog.minutes))
        .where(models.ActivityLog.date >= start, models.ActivityLog.date < nxt, or_(*cond))
        .group_by(day)
    ).all()
    return {d: int(m or 0) for d, m in rows}


def study_minutes_by_day(db: Session, start: str, end: str, credited: bool = False) -> dict[str, int]:
    """start〜end の日ごとの勉強の分。記録の無い日はキーが無い。
    credited=False はタイマーで計測した分、True は数える分（席にいた時間。study_minutes と同じ数え方）。
    画面の「勉強時間」はどこでも数える分を主に出し、計測した分は副に添える（2026-12-01：画面ごとに数が違っていた）"""
    return _minutes_by_day(db, start, end, STUDY_CATEGORIES_LIKE, STUDY_CATEGORIES_EXACT, credited=credited)


def study_minutes(db: Session, day: str | None = None) -> int:
    """その日（既定は今日）の勉強時間（分）＝ゲームの勉強目標に数える分。
    タイマーで計測した分のうち、カメラで席にいた分（credited_minutes。在席判定がオフの日は計測した分のまま）"""
    day = day or clock.today_str()
    return _minutes_by_day(db, day, day, STUDY_CATEGORIES_LIKE, STUDY_CATEGORIES_EXACT, credited=True).get(day, 0)


def study_measured_minutes(db: Session, day: str | None = None) -> int:
    """その日（既定は今日）のタイマーで計測した勉強の分（席にいたかを問わない。表示用）"""
    day = day or clock.today_str()
    return study_minutes_by_day(db, day, day).get(day, 0)


def refresh_minutes(db: Session, day: str | None = None) -> int:
    """その日（既定は今日）の気分転換の時間（分）"""
    day = day or clock.today_str()
    return _minutes_by_day(db, day, day, REFRESH_CATEGORIES_LIKE).get(day, 0)


def state_to_dict(row: models.DailyState, db: Session | None = None, day: str | None = None) -> dict:
    """状態行を画面に返す形の dict にする（勉強・気分転換の合計は記録から数える）"""
    if db is None:
        from sqlalchemy.orm import object_session
        db = object_session(row)
    return {
        "page": row.page,
        "current_task": _load_json(row.current_task),
        "start_time": row.start_time,
        "study_time_total": study_minutes(db, day) if db is not None else 0,   # 数える分（席にいた分）
        "study_measured_total": study_measured_minutes(db, day) if db is not None else 0,   # 計測した分
        "refresh_time_total": refresh_minutes(db, day) if db is not None else 0,
        "target_value": row.target_value,
        "target_locked": row.target_locked,
        "target_date": row.target_date,
        "last_was_refresh": row.last_was_refresh,
        "force_study_only": row.force_study_only,
        "mock_exam_done": row.mock_exam_done,
        "pending_review": _load_json(row.pending_review),
        "sos_task": _load_json(row.sos_task),
        "rolled_options": _load_json(row.rolled_options),
    }


def update_state(db: Session, changes: dict) -> models.DailyState:
    """状態の部分更新（渡されたキーだけ書き換える。commit は呼び出し側）。
    target_date はサーバー側で管理するため外から変更させない。"""
    row = get_or_create_state(db)
    for key, value in changes.items():
        if key == "target_date":
            continue
        if key in _STATE_JSON_FIELDS:
            setattr(row, key, _dump_json(value))
        elif hasattr(row, key) and key != "id":
            setattr(row, key, value)
    db.flush()
    return row
