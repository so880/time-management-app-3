"""⏱ 自動のタイマー（2026-11-19 依頼者の決定）：カメラと PC の様子から、勉強のタイマーを自動で始める・止める。

決まり（定数は policy.py の AUTOTIMER_*。判断は本体の1つのプロセスで、widget_api.autotimer_tick が約5秒ごとに呼ぶ）
- 自動で始める：タイマーが動いていない・席にいて画面に向かっている（在席の1分の判定が P で写真の疑いなし）・
  スマホ／深くもたれた姿勢と判定されていない（しきい値が当てはめられているときだけ見る）・ゲームを開いていない・
  動画サイト（制限のサイト。YouTube など）を開いていない、が AUTOTIMER_START_MIN 分続いたとき。
  開始の時刻はその最初の分の始めにさかのぼる。カメラを使ってよい時間（授業・面接の前後・特例・カメラ停止の外）だけ。
  直前の計測（手のタイマー・アプリの計測・前の自動の計測）が終わった後の分だけを使う（同じ時間を二重に数えない）
- 自動で止める：席を離れた（席にいない分が AUTOTIMER_AWAY_STOP_MIN 分続いた）・スマホの判定が
  AUTOTIMER_PHONE_STOP_MIN 分続いた・深くもたれた姿勢と判定された・ゲームを開いた・動画サイトを開いた・PC の様子が分からない。
  区間は集中が切れ始めた時刻まで（スマホ・離席の分、ゲーム・動画サイトを開いた後は入れない）
- 手のタイマー（小窓・アプリの集中モード）は、ゲームを開いたら止める。動画サイトでは止めない。
  席にいない（A）分が AUTOTIMER_AWAY_STOP_MIN 分続いたときも、離れた時刻までを記録して止める（2026-12-01 依頼者の決定。
  カメラ停止・カメラが使えない・暗い・在席判定オフの日・タイマーだけで数える習慣では止めない：_camera_judges）。
  止めた手のタイマーは尋ねずに、最後に「ゲームなし」と分かった時刻（cut_at）までの分を記録する
  （小窓は項目を選んでいればその項目、選んでいなければ「勉強」。2026-11-22 依頼者の希望）
- 止めた自動の計測は「保留」：本人が「何をしていましたか」に答えるまで何にも数えない（解放の判定にも入らない）。
  勉強 → 今日の勉強時間（ゲームの勉強目標）に数える／習慣 → その習慣の時間として数える（手のタイマーと同じ数え方）／
  いいえ・その日のうちに答えなかった分 → 数えない。数えるのは答えた日の 0 時以降で、カメラで席にいた分
  （services/presence.credited_seconds。勉強ではない状態 X の分は除く）だけ。記録の分数も席にいた分にする
  （画角外・記録だけの習慣を選んでも、席にいなかった時間は数えない）
- ゲームについては何も数えない

設定（settings。key/JSON。どれも /api/settings からは書けない：gate_api.PROTECTED_SETTING_KEYS）
  autotimer_enabled … オン・オフ（既定はオン。オフにするのは数えられる時間が減るだけなので、いつでもできる）
  autotimer_session … いま動いている自動の計測 {id, start, state: starting/running, sent_at, alive_at}（本体の再起動で消えない）
  autotimer_pending … 保留の一覧 [{id, start, end, day, minutes, reason, reason_label, status, ...}]
                      status：pending（答え待ち）／study／habit／no／expired（その日のうちに答えなかった）

メモリ（_lock で守る。本体を再起動すると消える）
  PC の様子（pc_tracker が約10秒ごとに送る）・手のタイマーをゲームで止めた印・手で止めたあとの待ち時間
"""
import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, time as dtime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import clock, crud, models, policy, sessions, widget_sessions
from . import activity, gate, habit_options, presence, quota

logger = logging.getLogger(__name__)

KEY_ENABLED = "autotimer_enabled"
KEY_SESSION = "autotimer_session"
KEY_PENDING = "autotimer_pending"
SETTING_KEYS = (KEY_ENABLED, KEY_SESSION, KEY_PENDING)

TASK_LABEL = "自動で計測中"          # 小窓に出す名前（記録の名前にはしない）
STUDY_CONTENT = "勉強（自動で計測）"  # 「勉強」と答えたときの記録の内容
CATEGORY = "勉強"
WIDGET_GRACE_SEC = 60     # 本体の起動直後、小窓が知らせてくるまで待つ長さ（その間は「小窓が閉じた」で止めない）
ALIVE_SAVE_SEC = 60       # 自動の計測の「最後に小窓が動いていた時刻」を保存する間隔
RESEND_STOP_SEC = 10      # 終わった自動の計測を小窓がまだ続けているとき、止める指示を出し直す間隔

REASONS = {
    "away": "席を離れた", "phone": "スマホを見ていた", "recline": "深くもたれた姿勢になった",
    "game": "ゲームを開いた", "video": "動画サイトを開いた", "pc_unknown": "PC の様子が分からなくなった",
    "manual": "手で止めた", "switch": "手で別の計測を始めた", "app": "アプリで計測を始めた",
    "widget": "小窓が閉じた", "off": "自動のタイマーをオフにした", "max": "8時間を超えた",
}
CHOICES = ("study", "habit", "no")

_lock = threading.RLock()
_pc: deque = deque()   # (本体が受け取った時刻, ゲーム, 動画サイト, ゲームの名前)
_mem: dict = {}


def _fresh_mem() -> dict:
    return {"loaded": False, "loaded_at": 0.0, "session": None, "pending": [], "rev": 0,
            "cooldown_until": 0.0, "last_end": 0.0, "manual_stopped_for": None, "focus_stopped_for": None,
            "stop_sent_at": 0.0, "alive_saved": 0.0,
            "status": {"state": "off", "text": "", "at": 0.0}}


_mem.update(_fresh_mem())


def reset_memory() -> None:
    """メモリを捨てる（次に DB から読み直す）。テスト・保存に失敗したときに使う"""
    with _lock:
        _mem.clear()
        _mem.update(_fresh_mem())
        _pc.clear()


def forget_saved() -> None:
    """保存できなかったとき：自動の計測・保留を次に DB から読み直す（PC の様子・待ち時間などは残す）"""
    with _lock:
        _mem["loaded"] = False


@dataclass
class TimerView:
    """タイマーの今の様子（widget_api が小窓・アプリの集中モード・iPhone のタイマーから作る）"""
    alive: bool = False                 # 小窓が動いている
    supports_auto: bool = False         # 小窓が自動の計測を扱える版か（古い小窓には始める指示を出さない）
    running: bool = False               # 小窓が計測中
    auto_id: str = ""                   # 小窓が計測中の自動の計測の番号（手のタイマーなら空）
    awaiting: bool = False              # 小窓で「何をやったか」を選んでいる途中
    started_at: float | None = None     # 小窓の計測を始めた時刻
    last_ping: float = 0.0              # 小窓が最後に知らせてきた時刻
    stopped_at: float | None = None     # 小窓が最後に止まった時刻（本体の時計）
    focus_started_at: float | None = None   # アプリの集中モードを始めた時刻（動いていなければ None）
    phone_running: bool = False         # iPhone のタイマーが動いている
    task: str = ""                      # 小窓の手のタイマーの項目（自動の計測・止まっているときは空）
    focus_task: str = ""                # アプリの集中モードの項目


# ---------- 設定・保存 ----------
def enabled(settings: dict) -> bool:
    v = settings.get(KEY_ENABLED)
    return True if v is None else bool(v)


def _load(db: Session, now_ts: float) -> None:
    if _mem["loaded"]:
        return
    s = crud.get_setting(db, KEY_SESSION)
    p = crud.get_setting(db, KEY_PENDING)
    _mem["session"] = dict(s) if isinstance(s, dict) and s.get("id") and s.get("start") else None
    _mem["pending"] = [dict(x) for x in p if isinstance(x, dict) and x.get("id")] if isinstance(p, list) else []
    ends = [float(x.get("end") or 0) for x in _mem["pending"]]
    _mem["last_end"] = max(ends, default=0.0)
    if _mem["pending"]:
        _mem["rev"] += 1   # 起動の後も、小窓が保留を読み直すように
    _mem["loaded"] = True
    _mem["loaded_at"] = now_ts


def _save_session(db: Session) -> None:
    crud.set_setting(db, KEY_SESSION, _mem["session"])


def _save_pending(db: Session) -> None:
    crud.set_setting(db, KEY_PENDING, _mem["pending"])
    _mem["rev"] += 1


def rev() -> int:
    """保留の一覧が変わるたびに増える番号（小窓が保留を読み直す合図。/api/widget/command の返事に付ける）"""
    with _lock:
        return int(_mem["rev"])


def pending_count(day: str | None = None) -> int:
    day = day or clock.today_str()
    with _lock:
        return sum(1 for p in _mem["pending"] if p.get("status") == "pending" and p.get("day") == day)


# ---------- PC の様子（pc_tracker） ----------
def note_pc(game: bool, video: bool, game_name: str = "", now_ts: float | None = None) -> None:
    """pc_tracker が約10秒ごとに送る PC の様子。時刻は本体の時計で受け取った時刻"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        _pc.append((now_ts, bool(game), bool(video), str(game_name or "")[:60]))
        while _pc and _pc[0][0] < now_ts - policy.AUTOTIMER_PC_KEEP_SEC:
            _pc.popleft()


def _bad(r) -> str:
    return "game" if r[1] else "video" if r[2] else ""


def _pc_latest(now_ts: float):
    """いちばん新しい PC の様子（古すぎれば None）"""
    if not _pc or now_ts - _pc[-1][0] > policy.AUTOTIMER_PC_STALE_SEC:
        return None
    return _pc[-1]


def _pc_clean_since(t0: float, now_ts: float) -> str:
    """t0 から今まで、PC の様子が途切れず届いていて、ゲーム・動画サイトが無かったか。問題なければ ""、
    あれば "game" / "video" / "pc_unknown" """
    stale = policy.AUTOTIMER_PC_STALE_SEC
    rows = [r for r in _pc if r[0] <= now_ts]
    before = [r for r in rows if r[0] <= t0]
    pts = ([before[-1]] if before and t0 - before[-1][0] <= stale else []) + [r for r in rows if r[0] > t0]
    if not pts:
        return "pc_unknown"
    for r in pts:
        if _bad(r):
            return _bad(r)
    prev = t0
    for r in pts:
        if r[0] - prev > stale:
            return "pc_unknown"
        prev = max(prev, r[0])
    return "" if now_ts - prev <= stale else "pc_unknown"


def _pc_stop(start: float, now_ts: float) -> tuple[float, str] | None:
    """自動の計測の間に、ゲーム・動画サイトを開いた／PC の様子が分からなくなった → (区間の終わり, 理由)。
    終わりは最後に「問題なし」と分かった時刻（開いたのはその後のどこか。数えない側に倒す）"""
    stale = policy.AUTOTIMER_PC_STALE_SEC
    last_ok = start
    for r in _pc:
        if r[0] < start:
            continue
        if r[0] > now_ts:
            break
        if _bad(r):
            return max(start, last_ok), _bad(r)
        if r[0] - last_ok > stale:
            return max(start, last_ok), "pc_unknown"
        last_ok = r[0]
    if now_ts - last_ok > stale:
        return max(start, last_ok), "pc_unknown"
    return None


def _game_cut(started_at: float | None, now_ts: float) -> float:
    """手のタイマーをゲームで止めるときの区切り（ここまでを記録する）。
    今のゲームの続きを見た最初の時刻の前で、最後に「ゲームなし」と分かった時刻（開いたのはその後のどこか。数えない側に倒す）。
    その時刻が無い・AUTOTIMER_PC_STALE_SEC より前なら、最初にゲームを見た時刻の AUTOTIMER_PC_STALE_SEC 前。
    始めた時刻より前にはしない"""
    stale = policy.AUTOTIMER_PC_STALE_SEC
    first_game = now_ts
    last_ok = None
    for r in reversed(_pc):
        if r[0] > now_ts:
            continue
        if r[1]:
            first_game = r[0]
            continue
        last_ok = r[0]
        break
    cut = last_ok if last_ok is not None and first_game - last_ok <= stale else first_game - stale
    if started_at is not None:
        cut = max(float(started_at), cut)
    return min(cut, now_ts)


def pc_info(now_ts: float | None = None) -> dict:
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        r = _pc_latest(now_ts)
    if r is None:
        return {"known": False, "game": False, "video": False, "game_name": ""}
    return {"known": True, "game": r[1], "video": r[2], "game_name": r[3]}


# ---------- 分ごとの判定 ----------
def _last_complete_min(now_ts: float) -> int:
    """判定に使える最後の分の番号（分が終わってから AUTOTIMER_DECIDE_DELAY_SEC たったもの）"""
    return int((now_ts - policy.AUTOTIMER_DECIDE_DELAY_SEC) // 60) - 1


def _activity_on(settings: dict) -> bool:
    """スマホ・深くもたれた姿勢の判定を使えるか（しきい値＝本人の基準が当てはめられているか）"""
    return activity.thresholds(settings)["baseline"] is not None


def _activity_verdicts(first_min: int, last_min: int) -> dict[int, str]:
    """見張りの候補から、分ごとの判定 {分の番号: "phone" / "recline"}（判定の無い分は入れない）。
    リクライニングは続いた分で決まるので、少し前から読む"""
    mins = activity.watch_minutes(first_min - policy.ACTIVITY_RECLINE_RUN_MIN, last_min)
    out = {}
    for (m, *_r), v in zip(mins, policy.activity_verdicts(mins)):
        if v and first_min <= m <= last_min:
            out[m] = v
    return out


def _ok_minute(state: str, live: bool) -> bool:
    return state == "P" and live


def _away_stop(db: Session, start: float, last_min: int) -> float | None:
    """席にいない分が AUTOTIMER_AWAY_STOP_MIN 分続いたら、その最初の分の始め（区間の終わり）"""
    first = int(start // 60)
    if last_min < first:
        return None
    run: list[int] = []
    for m, st, live in presence.minute_states(db, first, last_min):
        if _ok_minute(st, live):
            run = []
            continue
        run.append(m)
        if len(run) >= policy.AUTOTIMER_AWAY_STOP_MIN:
            return max(start, run[0] * 60.0)
    return None


def _activity_stop(start: float, last_min: int) -> tuple[float, str] | None:
    """スマホの判定が AUTOTIMER_PHONE_STOP_MIN 分続いた・深くもたれた姿勢と判定された → (その最初の分の始め, 理由)"""
    first = int(start // 60)
    if last_min < first:
        return None
    verdicts = _activity_verdicts(first, last_min)
    run: list[int] = []
    for m in range(first, last_min + 1):
        v = verdicts.get(m, "")
        if v == "recline":
            return max(start, m * 60.0), "recline"
        run = run + [m] if v == "phone" else []
        if len(run) >= policy.AUTOTIMER_PHONE_STOP_MIN:
            return max(start, run[0] * 60.0), "phone"
    return None


def _absent_stop(db: Session, start: float, last_min: int) -> float | None:
    """手のタイマー（2026-12-01 依頼者の決定）：席にいない（A）分が AUTOTIMER_AWAY_STOP_MIN 分続いたら、
    その最初の分の始め（ここまでを記録する）。自動のタイマーと同じ分数・同じ区切り方。
    ただし数えるのは A（カメラが顔を見なかった）だけ：カメラ停止・カメラが使えない（N）・暗い（D）は離席と判定できず、
    勉強ではない状態（X）・写真の疑いはそれぞれの決まりがあるので、ここでは止めない（続いた A の列も切れる）"""
    first = int(start // 60)
    if last_min < first:
        return None
    run: list[int] = []
    for m, st, _live in presence.minute_states(db, first, last_min):
        if st != "A":
            run = []
            continue
        run.append(m)
        if len(run) >= policy.AUTOTIMER_AWAY_STOP_MIN:
            return max(start, run[0] * 60.0)
    return None


def _new_minute(kind: str, started_at: float, last_min: int) -> bool:
    """その計測について、判定の出そろった最後の分が前に調べたときから進んだか（進んでいれば覚えて True）"""
    key = (kind, float(started_at))
    seen = _mem.setdefault("away_checked", {})
    if seen.get(key) == last_min:
        return False
    if len(seen) > 20:
        seen.clear()
    seen[key] = last_min
    return True


def _camera_judges(db: Session, settings: dict, task: str, day: str) -> bool:
    """その日・その項目の手のタイマーを、カメラの判定（席にいない）で止めてよいか。
    在席判定がオフの日は判定が無いので止めない。タイマーだけで数える習慣（画角外・カメラ停止・記録だけ）は
    カメラに映らないのが前提なので止めない（試運転の日は止める：自動のタイマーと同じくカメラの判定で動く）"""
    if not presence.enabled_on(settings, day):
        return False
    name = (task or "").strip()
    for it in quota.habits_for_date(db, day):
        if it.title == name and habit_options.timer_only(settings, it, day):
            return False
    return True


def _guard(db: Session, view: TimerView, now_ts: float) -> float:
    """自動の区間を始めてよい最も早い時刻＝直前の計測（手のタイマー・アプリの計測・前の自動の計測）が終わった時刻"""
    out = max(float(_mem["last_end"] or 0.0), widget_sessions.last_seen(db))
    if view.stopped_at:
        out = max(out, float(view.stopped_at))
    today = clock.today_str()
    last_log = db.execute(select(func.max(models.ActivityLog.date)).where(
        models.ActivityLog.date >= today, models.ActivityLog.date < clock.shift_day(today, 1))).scalar()
    if last_log:
        try:
            out = max(out, datetime.strptime(str(last_log)[:19], "%Y-%m-%d %H:%M:%S").timestamp())
        except ValueError:
            pass
    return min(out, now_ts)


def _hm(ts: float) -> str:
    return datetime.fromtimestamp(float(ts)).strftime("%H:%M")


# ---------- 保留 ----------
def _expire(today: str, now_ts: float) -> bool:
    """その日のうちに答えなかった保留を expired にし、古い記録を片づける。変えたら True"""
    changed = False
    keep_from = clock.shift_day(today, -policy.AUTOTIMER_KEEP_DAYS)
    out = []
    for p in _mem["pending"]:
        if p.get("status") == "pending" and str(p.get("day") or "") < today:
            p["status"] = "expired"
            p["closed_at"] = now_ts
            changed = True
        if p.get("status") != "pending" and str(p.get("day") or "") < keep_from:
            changed = True
            continue
        out.append(p)
    _mem["pending"] = out
    return changed


def _log(now_ts: float, text: str, *args) -> None:
    """止めた理由・始めた時刻・保留を作ったか捨てたかを backend.log に1行で残す（warning の水準。行の頭の時刻（applog）は
    書いた時刻なので、判断に使った本体の時計の時刻も文に入れる。findstr で日付から探せる）。画像・タイトル・個人の内容は書かない"""
    logger.warning("自動のタイマー %s " + text, datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S"), *args)


def _finish(db: Session, end: float, reason: str, now_ts: float) -> tuple[dict | None, str]:
    """いまの自動の計測を end で終える。AUTOTIMER_MIN_PENDING_MIN 分以上なら保留に足す（保存は呼び出し側の commit）。
    (保留 or None, 小窓に出す文) を返す。文は、保留を作ったなら「答えてください」、作らなかったならその理由"""
    sess = _mem["session"]
    if sess is None:
        return None, ""
    start = float(sess["start"])
    end = max(start, min(float(end), now_ts))
    minutes = int((end - start) // 60)
    label = REASONS.get(reason, reason)
    item = None
    if sess.get("state") != "running":
        why = "小窓が計測を始めていなかったので"
    elif minutes < policy.AUTOTIMER_MIN_PENDING_MIN:
        why = f"{minutes}分で{policy.AUTOTIMER_MIN_PENDING_MIN}分未満なので"
    else:
        why = ""
        item = {"id": sess["id"], "start": start, "end": end, "day": datetime.fromtimestamp(end).date().isoformat(),
                "minutes": minutes, "reason": reason, "reason_label": label,
                "status": "pending", "created_at": now_ts}
        _mem["pending"].append(item)
    _mem["session"] = None
    _mem["last_end"] = max(float(_mem["last_end"] or 0.0), end)
    if reason == "manual":
        _mem["cooldown_until"] = now_ts + policy.AUTOTIMER_COOLDOWN_MIN * 60
    _save_session(db)
    _save_pending(db)
    if item is not None:
        _log(now_ts, "止めました：%s（%s〜%s・%d分）→ 保留を作りました（番号 %s）", label, _hm(start), _hm(end), minutes,
             sess["id"])
        return item, f"自動の計測を止めました（{label}）。何をしていたか答えてください"
    _log(now_ts, "止めました：%s（%s〜%s・%d分）→ 保留にせず捨てました：%s（番号 %s）", label, _hm(start), _hm(end),
         minutes, why, sess["id"])
    return None, f"自動の計測を止めました（{label}）。{why}、数えません"


def measured_intervals(db: Session, now_ts: float | None = None) -> list[tuple[float, float]]:
    """自動のタイマーが計測した区間（いま動いているもの・保留・答えたものすべて）[(始め, 終わり)]。
    iPhone のタイマーの記録が PC の計測と重なった分を数えないのに使う（services/pc_timers）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        _load(db, now_ts)
        out = [(float(p["start"]), float(p["end"])) for p in _mem["pending"]]
        if _mem["session"] is not None:
            out.append((float(_mem["session"]["start"]), now_ts))
    return out


def covers(ts: float) -> bool:
    """その時刻が自動の計測（いま動いているもの・保留・答えたもの）の中か。勉強ではない状態の判定のお知らせ
    （記録だけの質問・本番の全画面）を自動の計測には出さないために使う（自動の計測では、静かに止めて確認するだけ）"""
    with _lock:
        sess = _mem["session"]
        if sess is not None and ts >= float(sess["start"]) - 60:
            return True
        return any(float(p["start"]) - 60 <= ts <= float(p["end"]) + 60 for p in _mem["pending"])


# ---------- 判断（約5秒ごと） ----------
def _set_status(state: str, text: str, now_ts: float, **extra) -> None:
    _mem["status"] = {"state": state, "text": text, "at": now_ts, **extra}


def tick(db: Session, view: TimerView, now_ts: float | None = None) -> list[dict]:
    """始める・止めるを判断する。戻り値＝してほしいこと（widget_api が小窓・アプリに伝える）：
    {"do": "start", "id", "started_at"}／{"do": "stop_auto", "id", "note"（小窓に出す文）}／
    {"do": "stop_manual", "reason", "cut_at"}／
    {"do": "stop_focus", "reason"}。commit は呼び出し側"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    settings = crud.get_all_settings(db)
    today = clock.today_str()
    acts: list[dict] = []
    with _lock:
        _load(db, now_ts)
        if _expire(today, now_ts):
            _save_pending(db)
        on = enabled(settings)
        latest = _pc_latest(now_ts)
        game_now = latest is not None and latest[1]

        # 手のタイマーは、ゲームを開いたら止める（尋ねずに、ゲームを開く前までの分を記録する。動画サイトでは止めない）
        if game_now and view.alive and view.running and not view.auto_id:
            key = view.started_at
            if _mem["manual_stopped_for"] != key:
                _mem["manual_stopped_for"] = key
                cut = _game_cut(view.started_at, now_ts)
                acts.append({"do": "stop_manual", "reason": "game", "cut_at": cut})
                _log(now_ts, "ゲームを開いたので手のタイマーを止めます（%s〜%s を尋ねずに記録）",
                     _hm(view.started_at) if view.started_at else "?", _hm(cut))
        if game_now and view.focus_started_at:
            if _mem["focus_stopped_for"] != view.focus_started_at:
                _mem["focus_stopped_for"] = view.focus_started_at
                acts.append({"do": "stop_focus", "reason": "game"})

        # 手のタイマーは、席にいない分が続いたら止める（2026-12-01 依頼者の決定。2026-11-19 の「離席では止めない」を
        # 置き換える）。離れた時刻（cut_at）までを尋ねずに記録する。戻ったら同じ項目を続きから始められる（resume）
        # 判定の出そろった分が増えたときだけ調べる（5秒ごとに8時間ぶんの判定を読み直さない。2026-12-01）
        last_min = _last_complete_min(now_ts)
        if (view.alive and view.running and not view.auto_id and view.started_at
                and _mem["manual_stopped_for"] != view.started_at
                and _new_minute("manual", view.started_at, last_min)
                and _camera_judges(db, settings, view.task, today)):
            cut = _absent_stop(db, float(view.started_at), last_min)
            if cut is not None:
                _mem["manual_stopped_for"] = view.started_at
                acts.append({"do": "stop_manual", "reason": "away", "cut_at": cut, "resume": True})
                _log(now_ts, "席を離れたので手のタイマーを止めます（%s〜%s を尋ねずに記録）", _hm(view.started_at), _hm(cut))
        if (view.focus_started_at and _mem["focus_stopped_for"] != view.focus_started_at
                and _new_minute("focus", view.focus_started_at, last_min)
                and _camera_judges(db, settings, view.focus_task, today)):
            cut = _absent_stop(db, float(view.focus_started_at), last_min)
            if cut is not None:
                _mem["focus_stopped_for"] = view.focus_started_at
                acts.append({"do": "stop_focus", "reason": "away", "cut_at": cut})
                _log(now_ts, "席を離れたので集中モードを終えます（%s〜%s を記録）", _hm(view.focus_started_at), _hm(cut))

        if _mem["session"] is not None:
            acts += _tick_session(db, view, settings, on, now_ts)
        elif view.alive and view.running and view.auto_id:
            # 終わった自動の計測を小窓がまだ続けている（本体の再起動・指示が届かなかった）：止める（記録はしない）
            if now_ts - _mem["stop_sent_at"] >= RESEND_STOP_SEC:
                _mem["stop_sent_at"] = now_ts
                note = "自動の計測を止めました（本体ではすでに終わっていました）"
                acts.append({"do": "stop_auto", "id": view.auto_id, "note": note})
                _log(now_ts, "終わった自動の計測を小窓が続けているので、止める指示を出しました（番号 %s）", view.auto_id)
        if _mem["session"] is None and not any(a["do"] == "stop_auto" for a in acts):
            act = _maybe_start(db, view, settings, on, now_ts)
            if act:
                acts.append(act)
        # スマホ・深くもたれた姿勢の判定の数値を頼む：自動の計測の間と、席にいてタイマーが動いていないとき
        watch = on and (_mem["session"] is not None or (not view.running and presence.face_recent(now_ts)))
    activity.note_watch(watch, now_ts)
    return acts


def _tick_session(db: Session, view: TimerView, settings: dict, on: bool, now_ts: float) -> list[dict]:
    sess = _mem["session"]
    sid = sess["id"]
    start = float(sess["start"])
    mine = view.alive and view.running and view.auto_id == sid
    if sess.get("state") == "starting":
        if mine:
            sess["state"] = "running"
            sess["alive_at"] = now_ts
            _save_session(db)
            _log(now_ts, "小窓が計測を始めました（%s から・番号 %s）", _hm(start), sid)
        elif now_ts - float(sess.get("sent_at") or 0) > policy.AUTOTIMER_START_CONFIRM_SEC:
            _mem["session"] = None   # 小窓が始めなかった（何も数えない・確認も出さない）
            _save_session(db)
            _set_status("idle", "小窓が自動の計測を始めませんでした", now_ts)
            _log(now_ts, "小窓が%d秒たっても計測を始めなかったので取りやめました（番号 %s）",
                 policy.AUTOTIMER_START_CONFIRM_SEC, sid)
            return []
        else:
            _set_status("starting", "自動の計測を始めています", now_ts, since=start)
            return []
    cands: list[tuple[float, str]] = []
    if not on:
        cands.append((now_ts, "off"))
    if not view.alive:
        if now_ts - _mem["loaded_at"] > WIDGET_GRACE_SEC:
            last = view.last_ping if view.last_ping > 0 else float(sess.get("alive_at") or start)
            cands.append((last, "widget"))
    elif view.running and view.auto_id != sid:
        cands.append((view.started_at or now_ts, "switch"))
    elif not view.running:
        cands.append((view.stopped_at or now_ts, "manual"))
    if view.focus_started_at:
        cands.append((view.focus_started_at, "app"))
    if now_ts - start >= sessions.MAX_LOG_MINUTES * 60:
        cands.append((start + sessions.MAX_LOG_MINUTES * 60, "max"))
    last_min = _last_complete_min(now_ts)
    away = _away_stop(db, start, last_min)
    if away is not None:
        cands.append((away, "away"))
    if _activity_on(settings):
        act = _activity_stop(start, last_min)
        if act is not None:
            cands.append(act)
    # PC の様子は本体のメモリだけにある：本体を再起動したあとは、起動した時刻から確かめる
    # （止まっていた間はカメラのサンプルも届かず、その分は席にいた分として数えない＝離席と同じ扱い）
    pc = _pc_stop(max(start, float(_mem["loaded_at"] or 0.0)), now_ts)
    if pc is not None:
        cands.append(pc)
    if not cands:
        if mine and now_ts - float(_mem["alive_saved"] or 0) >= ALIVE_SAVE_SEC:
            sess["alive_at"] = now_ts
            _mem["alive_saved"] = now_ts
            _save_session(db)
        _set_status("running", f"{_hm(start)} から自動で計測中", now_ts, since=start)
        return []
    end, reason = min(cands, key=lambda c: c[0])
    _item, note = _finish(db, end, reason, now_ts)
    _set_status("idle", note, now_ts)
    if mine:
        _mem["stop_sent_at"] = now_ts
        return [{"do": "stop_auto", "id": sid, "note": note}]
    return []


def _maybe_start(db: Session, view: TimerView, settings: dict, on: bool, now_ts: float) -> dict | None:
    """始める条件を確かめる。そろっていれば自動の計測を作り、始める指示を返す（そろっていなければ理由を状態に書く）"""
    def no(text):
        _set_status("off" if not on else "idle", text, now_ts)
        return None
    if not on:
        return no("自動のタイマーはオフです")
    if not view.alive:
        return no("小窓が閉じています")
    if not view.supports_auto:
        return no("小窓が古い版です（restart_all で新しくしてください）")
    if view.awaiting:
        return no("小窓で「何をやった？」の選択を待っています（選ぶと、自動で始められるようになります）")
    if view.running:
        return no("自動の計測が動いています" if view.auto_id else f"小窓のタイマーで「{view.task or 'タスク未選択'}」を計測中です")
    if view.focus_started_at:
        return no("アプリで計測中です")
    if view.phone_running:
        return no("iPhone のタイマーが動いています")
    cool = float(_mem["cooldown_until"] or 0)
    if now_ts < cool:
        return no(f"手で止めたので {_hm(cool)} まで自動では始めません")
    if not presence.camera_allowed(now_ts):
        return no("カメラを使わない時間です（授業・面接の前後・特例・時間外など）")
    last_min = _last_complete_min(now_ts)
    first_min = last_min - policy.AUTOTIMER_START_MIN + 1
    w0 = first_min * 60.0
    states = presence.minute_states(db, first_min, last_min)
    if not all(_ok_minute(st, live) for _m, st, live in states):
        return no(f"席にいて画面に向かっている分が{policy.AUTOTIMER_START_MIN}分続くと、自動で始めます")
    pc = _pc_clean_since(w0, now_ts)
    if pc == "game":
        return no("ゲームが開いています")
    if pc == "video":
        return no("動画サイト（YouTube など制限のサイト）が開いています")
    if pc:
        return no("PC の様子が分かりません（pc_tracker が動いていません）")
    if _activity_on(settings) and _activity_verdicts(first_min, last_min):
        return no("スマホ・深くもたれた姿勢と判定された分があります")
    if w0 < _guard(db, view, now_ts):
        return no(f"直前の計測のあと、条件のそろった分が{policy.AUTOTIMER_START_MIN}分続くと始めます")
    sid = f"auto-{int(w0)}"
    _mem["session"] = {"id": sid, "start": w0, "state": "starting", "sent_at": now_ts, "alive_at": now_ts}
    _save_session(db)
    _set_status("starting", "自動の計測を始めています", now_ts, since=w0)
    _log(now_ts, "始める指示を出しました（%s から・番号 %s）", _hm(w0), sid)
    return {"do": "start", "id": sid, "started_at": w0}


def status(now_ts: float | None = None) -> dict:
    """いまの様子（画面の表示用）{"state", "text", "session": {id, start, state} or None, "pc"}"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        sess = _mem["session"]
        st = dict(_mem["status"])
        cur = {"id": sess["id"], "start": sess["start"], "state": sess.get("state")} if sess else None
    return {**st, "session": cur, "pc": pc_info(now_ts)}


# ---------- 保留の一覧と答え ----------
def habit_titles(db: Session, day: str | None = None) -> list[str]:
    """答えの選択肢にする今日の習慣（スマホの記録の名前は除く）"""
    day = day or clock.today_str()
    out = []
    for it in quota.habits_for_date(db, day):
        if it.title and it.title not in out and not quota.is_phone_title(it.title):
            out.append(it.title)
    return out


def _day_start(day: str) -> float:
    return datetime.combine(clock.parse_date(day), dtime.min).timestamp()


def _clip(p: dict, day: str) -> tuple[float, float]:
    """数える区間：答えた日の 0 時以降だけ（前の日の分は、その日のうちに答えていないので数えない）"""
    return max(float(p["start"]), _day_start(day)), float(p["end"])


def _credited_min(db: Session, a: float, b: float, day: str) -> int:
    if b <= a:
        return 0
    sec = presence.credited_seconds(db, [(a, b)]).get(day, {}).get("credited", 0.0)
    return int(round(sec, 3) // 60)


def pending_list(db: Session, now_ts: float | None = None, with_credit: bool = True) -> dict:
    """今日の保留と、最近の答え（画面・小窓の表示用。読むだけ）。数える分の見込み（席にいた分）も付ける。
    前の日の答えていない保留は「期限切れ」として出す（保存の書き換えは約5秒ごとの tick が行う）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    today = clock.today_str()
    with _lock:
        _load(db, now_ts)
        items = [dict(p) for p in _mem["pending"]]
        r = int(_mem["rev"])
    out_pending, out_done = [], []
    for p in sorted(items, key=lambda x: float(x["start"])):
        if p.get("status") == "pending" and str(p.get("day") or "") < today:
            p["status"] = "expired"
        row = {**p, "start_hm": _hm(p["start"]), "end_hm": _hm(p["end"])}
        if p.get("status") == "pending":
            if with_credit:
                a, b = _clip(p, today)
                row["credited_estimate"] = _credited_min(db, a, b, today)
            out_pending.append(row)
        else:
            out_done.append(row)
    return {"pending": out_pending, "recent": list(reversed(out_done))[:10], "habits": habit_titles(db, today),
            "rev": r}


class AnswerError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def answer(db: Session, pid: str, choice: str, habit: str = "", now: datetime | None = None) -> dict:
    """保留への答え。勉強 → 今日の勉強時間に、習慣 → その習慣の時間に数える（席にいた分だけ）。いいえ → 数えない。
    答えた日の 0 時以降の分だけを数え、記録の分数も席にいた分にする。1つの保留に答えられるのは1回だけ。
    commit は呼び出し側（記録と保留の答えを同じ commit にする）"""
    now = now or clock.now()
    now_ts = now.timestamp()
    today = clock.today_str(now)
    if choice not in CHOICES:
        raise AnswerError(422, "答えは 勉強／習慣／いいえ のどれかです")
    habit = (habit or "").strip()
    with _lock:
        _load(db, now_ts)
        p = next((x for x in _mem["pending"] if x.get("id") == pid), None)
        if p is None:
            raise AnswerError(404, "その自動の計測は見つかりません")
        if p.get("status") == "expired" or (p.get("status") == "pending" and str(p.get("day") or "") < today):
            raise AnswerError(410, "その日のうちに答えなかったので、数えません")
        if p.get("status") != "pending":
            raise AnswerError(409, "その自動の計測には、もう答えています")
        if choice == "habit" and habit not in habit_titles(db, today):
            raise AnswerError(422, "今日の習慣から選んでください")
        credited = 0
        habit_level = ""
        if choice in ("study", "habit"):
            a, b = _clip(p, today)
            credited = _credited_min(db, a, b, today)
            if credited > 0:
                content = habit if choice == "habit" else STUDY_CONTENT
                note = f"⏱ 自動で計測（{_hm(a)}〜{_hm(b)}。席にいた分だけを記録）"
                # シートのやることには結び付けない（あとで「このやることに付ける」：2026-12-03 起こりうること 23）
                rec = sessions.record_session(db, category=CATEGORY, content=content, minutes=credited, end_ts=b,
                                              note=note, now=now, intervals=[(a, b)], sheet_link=False)
                credited = rec.credited
                habit_level = rec.habit_level
        p.update({"status": choice, "habit": habit if choice == "habit" else "", "credited": credited,
                  "closed_at": now_ts})
        _save_pending(db)
    gate.publish_gate(db, now)
    return {"ok": True, "id": pid, "status": choice, "credited_minutes": credited, "habit_level": habit_level}
