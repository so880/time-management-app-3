"""計測した時間を履歴（activity_log）に書く共通の処理。

使う場所（同じ書き方を4か所に持たないため、ここだけで書く）:
- 小窓の記録（POST /api/logs。widget_sessions で確かめた分数まで）
- アプリの集中モードの「終了」「短い課題で早期修了」「集中切れ（SOS）」（focus_api）
- スマホからの「PC の計測を止めて記録」（widget_api.pc_timer_stop）
- iPhone のタイマーの記録の取り込み（phone_inbox._import_study。習慣の自動完了はしない：habit=False）
- 2026-11-06 より前の形のふりかえり（終了の時点で記録していなかったもの）

決まり:
- 1件の分数は 0〜MAX_LOG_MINUTES（8時間）に収める（消し忘れ・大きな値で目標を満たす抜け道を防ぐ）
- 計測が0時をまたいでいたら、前日分と今日分に分けて記録する（crud.split_minutes_by_day）。
  ふりかえりの詳細（やったこと・満足度など）は最後（今日）の記録にだけ付ける
- 習慣の自動完了は「記録を書いたその時点」で判定する（ふりかえりを開くか・閉じるかに左右されない）：
  カテゴリに「勉強」を含む記録（勉強・勉強(短縮修了)）だけが対象で、「中断」「気分転換」は対象外。
  数えるのは今日の0時以降の分だけで、今日の PC のタイマーの記録の合計が規定時間以上なら完了、5分以上なら着手
  （quota.auto_complete_habit_by_study。何回に分けて計測してもよい。2026-11-08 依頼者の決定）。
  習慣はチェック（自己申告）では完了にならず、PC のタイマーの記録でだけ完了になる（制限の決まりは変えない）
- 在席の確かめ（2026-11-10 依頼者の決定）：記録ごとに「数える分」（credited_minutes）を書く。
  ＝計測した区間のうち、カメラで席にいた分（services/presence.credited_parts。在席判定がオフの日は計測した分のまま）。
  習慣の完了（timer_only の習慣を除く）・ゲームの勉強目標はこの分で数える。区間は小窓なら本体が確かめた ping の区間
  （widget_sessions.claim）、ほかは「終わった時刻から計測した分さかのぼった区間」
- シート（Google スプレッドシート）のやることとの結び付き（2026-12-03 第2段階）：PC の計測の「勉強」の記録だけ、
  services/sheet_time.record_link で表 sheet_task_time に行を足す（開始のときに渡された sheet_task_id か、今日やる分の
  名前の一致）。スマホの記録（habit=False）・自動のタイマーの記録（sheet_link=False）は結び付けない
- commit はしない（呼び出し側の API が最後に1回だけ commit する）
"""
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock, crud, models
from .services import presence, quota, sheet_time

logger = logging.getLogger(__name__)

MAX_LOG_MINUTES = 480            # 1件の記録の上限（分）＝8時間

# 記録が増えた回数（メモリだけ）。小窓・スマホからの記録を commit したあとに増やし、GET /api/widget/status の rev で返す。
# アプリはこの番号が変わったら今日の勉強時間・習慣・制限の状態を読み直す（止めた直後の表示と記録のずれを無くす）
_record_rev = {"n": 0}


def bump_record_rev() -> None:
    _record_rev["n"] += 1


def record_rev() -> int:
    return _record_rev["n"]


# 最後に書いた記録の「計測 ○分のうち数えた ○分」（メモリだけ）。本体が手のタイマーを止めたとき、アプリに
# 「席を離れたので ○時○分で止めました。計測 ○分・数えたのは ○分」と出すのに使う（widget/status の last_stop）
# 番号（seq）つきで最近のものを残す：スマホの停止の合図で止めた結果は「止めた後に書いたこの番号の記録」だけを見る
# （止めた後に増えた記録をまとめて足すと、同じ時間の別の記録が混ざる。2026-12-01 統合）
_recent_records: deque = deque(maxlen=10)
_record_seq = {"n": 0}


def note_last_record(content: str, end_ts: float, counted: dict, source: str = "widget") -> None:
    """PC のタイマーの記録を書いた（source：widget＝小窓の POST /api/logs／app＝集中モード）。
    counted は services/counting.summary（計測 ○分のうち数えた ○分・内訳）"""
    _record_seq["n"] += 1
    _recent_records.append({"seq": _record_seq["n"], "content": content, "end_ts": float(end_ts),
                            "counted": counted, "source": source})


def last_record() -> dict | None:
    return dict(_recent_records[-1]) if _recent_records else None


def record_seq() -> int:
    """いまの記録の番号（これより後に書いた記録を records_after で読む）"""
    return _record_seq["n"]


def records_after(seq: int) -> list[dict]:
    return [dict(r) for r in _recent_records if r["seq"] > seq]


def reset_records() -> None:
    """テスト用：覚えている記録を消す"""
    _recent_records.clear()
DEFAULT_BGM = "設定BGM"
SPLIT_NOTE = "日付をまたいだため分割"
DETAIL_KEYS = ("done_text", "progress", "focus", "satisfaction")


@dataclass
class Recorded:
    """record_session の結果"""
    logs: list = field(default_factory=list)   # 書いた履歴の行（古い日が先）
    minutes: int = 0                            # 記録した合計の分
    today_minutes: int = 0                      # そのうち今日の分
    habit_level: str = ""                       # 習慣を自動で完了にしたら "full" / "min"
    credited: int = 0                           # 数えた分の合計（カメラで席にいた分）
    intervals: list = field(default_factory=list)   # 数える分を調べた区間 [(始め, 終わり)]（数えなかった内訳の表示用）


def counts_for_habit(category: str) -> bool:
    """その記録で習慣を自動完了にしてよいカテゴリか（「勉強」を含むもの）"""
    return "勉強" in (category or "")


def clamp_minutes(minutes) -> int:
    return max(0, min(int(minutes or 0), MAX_LOG_MINUTES))


def record_session(db: Session, *, category: str, content: str, minutes: int, end_ts: float,
                   note: str = "", details: dict | None = None, bgm: str = DEFAULT_BGM,
                   now: datetime | None = None, habit: bool = True,
                   intervals: list[tuple[float, float]] | None = None, sheet_task_id: str = "",
                   started_via: str = "", sheet_link: bool = True) -> Recorded:
    """end_ts（終わった時刻の UNIX 秒）に終わった minutes 分の計測を記録する（上の決まりのとおり）。
    habit=False なら習慣の自動完了をしない（スマホの記録：習慣は PC のタイマーでだけ完了にする決まり）。
    intervals：計測した区間 [(始め, 終わり)]（UNIX 秒。小窓は本体が確かめた ping の区間）。
    無ければ end_ts から minutes 分さかのぼった区間。数える分（席にいた分）はこの区間で調べる。
    sheet_task_id・started_via：シートのやることの ID と、どこから始めたか（sheet_time.VIA）。
    sheet_link=False なら結び付けない（自動のタイマーの記録）"""
    now = now or clock.now()
    minutes = clamp_minutes(minutes)
    details = details or {}
    # 計測中に習慣の名前を変えた：古い名前で届いた記録も、その習慣の新しい名前で書く（quota.resolve_habit_title）
    content = quota.resolve_habit_title(db, content, clock.today_str(now))
    parts = crud.split_minutes_by_day(end_ts, minutes)
    split = len(parts) > 1
    out = Recorded(minutes=minutes, intervals=list(intervals or [(end_ts - minutes * 60, end_ts)]))
    credited = presence.credited_parts(db, parts, out.intervals)
    for i, ((when, mins, _day), cmin) in enumerate(zip(parts, credited)):
        last = i == len(parts) - 1
        extra = {k: str(details.get(k) or "") for k in DETAIL_KEYS} if last else {}
        out.logs.append(crud.add_log(db, when, category, content, bgm, mins,
                                     note=(f"{note}（{SPLIT_NOTE}）" if note else SPLIT_NOTE) if split else note,
                                     credited_minutes=cmin, **extra))
        out.credited += cmin
    db.flush()
    today = clock.today_str(now)
    out.today_minutes = sum(m for _, m, d in parts if d == today)
    if habit and counts_for_habit(category) and out.today_minutes > 0:
        # 今書いた記録は flush 済みなので、合計（habit_minutes_on）に入っている。まだ記録になっていない分は無い
        out.habit_level = quota.auto_complete_habit_by_study(db, content, 0, now)
    if habit and sheet_link and counts_for_habit(category) and bgm != PHONE_BGM and out.logs:
        # シートとの結び付けは付け足し：失敗しても記録そのもの（勉強時間・習慣の完了）は残す（セーブポイントで結び付けだけ戻す）
        try:
            with db.begin_nested():
                sheet_time.record_link(db, out.logs, content=content, sheet_task_id=sheet_task_id,
                                       started_via=started_via, today=today)
        except Exception:
            logger.exception("記録をシートのやることに結び付けられませんでした（記録は残します）")
    return out


PHONE_BGM = "スマホ"   # iPhone のタイマーの取り込み（phone_inbox）が書く記録の bgm


def latest_log_id(db: Session) -> int:
    """いちばん新しい記録の番号（無ければ 0）。スマホから止めた後に増えた記録を見分けるのに使う（gcal_sync）"""
    return int(db.execute(select(func.max(models.ActivityLog.id))).scalar() or 0)


def recorded_since(db: Session, after_id: int) -> tuple[int, int, int]:
    """after_id より後の PC の記録（iPhone のタイマーの取り込みを除く）の (件数, 計測した分, 数えた分)。
    数えた分が NULL の古い記録は計測した分のまま数える（crud.study_minutes と同じ）"""
    rows = db.execute(select(models.ActivityLog.minutes, models.ActivityLog.credited_minutes)
                      .where(models.ActivityLog.id > after_id, models.ActivityLog.bgm != PHONE_BGM)).all()
    return (len(rows), sum(int(m or 0) for m, _ in rows),
            sum(int(m or 0) if c is None else int(c) for m, c in rows))


def add_details(log: models.ActivityLog | None, details: dict) -> None:
    """ふりかえりの詳細を、終了の時点で書いた記録に書き足す"""
    if log is None:
        return
    for k in DETAIL_KEYS:
        setattr(log, k, str(details.get(k) or ""))
