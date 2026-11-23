"""小窓（quick_widget.py）とのやり取りの API：生存確認・計測状態・アプリからの開始／停止の指示。

小窓は20秒ごとに ping を送ってくる。60秒来なければ「閉じられた」とみなし、
ホームに「🪟 小窓を表示」ボタンが現れる → 押すとここから pythonw で起動する。
アプリ → 小窓への指示（「この習慣でタイマー開始」「止めて記録」）は90秒で失効し、
小窓は GET /api/widget/command を1秒ごとに見に来る（以前は ping の返事でも渡していたが、渡り道を1つにした。2026-11-08）。
指示には番号（id）を付け、小窓が「その番号を受け取った」と返す（?ack=番号）まで同じ指示を渡し続ける
（2026-11-09：問い合わせの返事が時間切れで小窓に届かないと、本体では消えたのに小窓は動き続け、
アプリの「終了して記録」が効かないことがあった）。小窓は同じ番号の指示を1回だけ実行する。
ack を送らない古い小窓には、従来どおり1回だけ渡して消す。

状態はメモリだけ（WidgetState。複数の要求が同時に来ても壊れないようにロックで守る）。
計測の時間そのものの確認は widget_sessions（DB に保存）、記録は sessions.record_session。
"""
import itertools
import logging
import math
import subprocess
import threading
import time
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from . import clock, config, crud, focus_api, gcal_sync, schemas, sessions, widget_sessions
from .database import SessionLocal, get_db
from .services import activity, autotimer, gate, presence, quota

router = APIRouter()
logger = logging.getLogger(__name__)

WIDGET_ALIVE_SEC = 60     # 最後の ping からこれ以内なら小窓は動いている
WIDGET_COMMAND_TTL = 90   # アプリからの指示の有効期限（秒）
STALE_WINDOW_SEC = 300   # これ以内に作られた古い状態は、新しい状態を上書きしない
WIDGET_SCRIPT = config.DESKTOP_DIR / "quick_widget.py"
# 指示の番号。本体を再起動しても前の番号と重ならないよう、起動した時刻（ミリ秒）から数える
_COMMAND_IDS = itertools.count(int(time.time() * 1000))
_NO_COMMAND = {"id": 0, "start": "", "stop": False, "at": 0.0, "auto": None, "auto_stop": "", "replace_auto": False,
               "record_reason": "", "cut_at": None, "auto_note": ""}
AUTO_FEATURE = "auto"   # 小窓が ping の features で知らせる「自動の計測を扱える」印（古い小窓には自動で始める指示を出さない）


class WidgetState:
    """小窓の最新の状態と、小窓への指示（メモリだけ。本体を再起動すると消える）"""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.last_ping = 0.0
            self.running = False
            self.task = ""
            self.elapsed_sec = 0
            self.started_at: float | None = None
            self.sent_at: float | None = None   # 最後に使った状態の sent_at（古い状態で上書きしないため）
            self.awaiting = False   # 小窓が止めたあと「何をやったか」を選んでいる途中（記録はまだ）
            self.auto_id = ""       # 計測中の自動の計測の番号（services/autotimer。手のタイマーなら空）
            self.supports_auto = False
            self.stopped_at: float | None = None   # 計測中 → 止まった、を受け取った時刻（本体の時計）
            self.closed_at = 0.0    # 小窓が「閉じた」と知らせた時刻
            self._command = dict(_NO_COMMAND)
            # アプリ・スマホから「止めて」と頼んだ時刻。小窓が止まった知らせを送るまで（最長 WIDGET_COMMAND_TTL）、
            # 画面には「止まった」と見せる（小窓が指示を受け取るまでの 1〜2 秒、アプリの経過時間が進み続けないように）
            self.stop_requested_at: float | None = None

    # ---- 状態 ----
    def alive(self, now: float | None = None) -> bool:
        """小窓が動いているか（最後の ping から WIDGET_ALIVE_SEC 以内）"""
        return ((clock.timestamp() if now is None else now) - self.last_ping) < WIDGET_ALIVE_SEC

    def measuring(self, now: float | None = None) -> bool:
        """小窓が動いていて、計測中か（本当の状態。止める指示を出した直後もまだ True）"""
        return self.alive(now) and bool(self.running)

    def stopping(self, now: float | None = None) -> bool:
        """止める指示を出して、小窓が止まった知らせをまだ送っていない間（指示の有効期限まで）"""
        now = clock.timestamp() if now is None else now
        at = self.stop_requested_at
        return at is not None and self.running and now - at < WIDGET_COMMAND_TTL

    def shown_running(self, now: float | None = None) -> bool:
        """画面（アプリ・スマホ）に「計測中」と見せるか：計測中で、止める指示を出していない"""
        return self.measuring(now) and not self.stopping(now)

    def started(self) -> float | None:
        """小窓の計測を始めた時刻（UNIX 秒）。小窓が送った値、古い小窓なら ping の時刻 − 経過秒"""
        st = self.started_at
        if st is None and self.running:
            st = self.last_ping - self.elapsed_sec
        return st

    def elapsed(self, now: float) -> int:
        """計測の経過秒＝ floor(今 − 始めた時刻)。アプリも同じ式で数えるので表示がずれない"""
        st = self.started()
        if st is None:
            return 0
        return max(0, min(int(now - st), sessions.MAX_LOG_MINUTES * 60))

    def update(self, body: schemas.WidgetPing, now: float) -> bool:
        """ping・状態の知らせの内容を取り込む。前に使った状態より古いもの（sent_at が小さい）は生存の印だけ更新して
        中身は使わない（False を返す）"""
        with self._lock:
            self.last_ping = now
            # 遅れて届いた状態は数秒以内の差。大きく戻っているのは PC の時計を戻したとき（新しい状態として使う）
            if (body.sent_at is not None and self.sent_at is not None
                    and 0 < self.sent_at - body.sent_at <= STALE_WINDOW_SEC):
                return False
            if body.sent_at is not None:
                self.sent_at = float(body.sent_at)
            if not body.running:
                self.stop_requested_at = None   # 止まった（指示どおりでも、小窓で止めても）
                if self.running:
                    self.stopped_at = now
            self.supports_auto = AUTO_FEATURE in (body.features or [])
            self.auto_id = str(body.auto or "") if body.running else ""
            self.running = body.running
            self.awaiting = bool(body.awaiting) and not body.running
            self.task = body.task
            self.elapsed_sec = max(0, min(body.elapsed_sec, sessions.MAX_LOG_MINUTES * 60))
            started_at = None
            if body.running:
                st = body.started_at
                # 読めない値・未来の時刻（時計の小さなずれは許す）・記録の上限より前は使わず、経過秒から出す
                if st is not None and math.isfinite(st) and now - sessions.MAX_LOG_MINUTES * 60 <= st <= now + 5:
                    started_at = min(float(st), now)
                else:
                    started_at = now - self.elapsed_sec
            self.started_at = started_at
            return True

    # ---- 指示 ----
    def take_command(self, now: float | None = None, ack: int | None = None) -> dict:
        """待っている指示を返す。start は止まっているとき、stop は計測中のときだけ渡す（渡せない指示は消す）。
        ack（小窓が最後に受け取った指示の番号）が来たら：その番号の指示は消し、まだなら番号つきで渡し続ける。
        ack を送らない古い小窓には1回だけ渡して消す"""
        now = clock.timestamp() if now is None else now
        out = {}
        with self._lock:
            c = self._command
            if not c["id"]:
                return out
            if now - c["at"] >= WIDGET_COMMAND_TTL or (ack is not None and ack == c["id"]):
                self._command = dict(_NO_COMMAND)
                return out
            # 自動の計測の間は、アプリからの開始で手のタイマーに切り替えられる（replace_auto）
            if c["start"] and (not self.running or (c.get("replace_auto") and self.auto_id)):
                out["start"] = c["start"]
                if c.get("auto"):
                    out["auto"] = dict(c["auto"])
                if self.running:
                    out["replace_auto"] = True
            # 自動の計測を止める指示（auto_stop）は、その番号の自動の計測にだけ渡す（手のタイマーを止めない）
            if c["stop"] and self.running and (not c.get("auto_stop") or c["auto_stop"] == self.auto_id):
                out["stop"] = True
                if c.get("auto_stop"):
                    out["auto_stop"] = c["auto_stop"]
                    if c.get("auto_note"):
                        out["auto_note"] = c["auto_note"]   # 保留を作ったか（答えてください）・作らなかった理由
                # 本体が自動で止める手のタイマー：小窓は尋ねずに cut_at（無ければ止めた時刻）までの分を記録する
                if c.get("record_reason"):
                    out["record_reason"] = c["record_reason"]
                    if c.get("cut_at") is not None:
                        out["cut_at"] = c["cut_at"]
            if not out or ack is None:
                self._command = dict(_NO_COMMAND)
            else:
                out["id"] = c["id"]
        return out

    def set_command(self, **kw) -> None:
        """新しい指示で前の指示を置き換える（後から頼んだほうだけが残る：止めてと頼んだら、待っている開始は捨てる）"""
        with self._lock:
            now = clock.timestamp()
            self._command = {"id": next(_COMMAND_IDS), "start": kw.get("start") or "",
                             "stop": bool(kw.get("stop")), "at": now, "auto": kw.get("auto"),
                             "auto_stop": kw.get("auto_stop") or "", "replace_auto": bool(kw.get("replace_auto")),
                             "record_reason": kw.get("record_reason") or "", "cut_at": kw.get("cut_at"),
                             "auto_note": kw.get("auto_note") or ""}
            if kw.get("stop"):
                self.stop_requested_at = now
            if kw.get("start"):
                self.stop_requested_at = None


widget = WidgetState()


# ---------- スマホ用ページとのつなぎ（main がスマホの確認のループ gcal_sync.phone_poll_loop に渡す） ----------
def pc_timer_state() -> dict:
    """PC 側で動いている計測（小窓 or アプリの集中モード）。スマホ用ページに見せるため gcal_sync.phone_sync_once に渡す"""
    now = clock.timestamp()
    if widget.stopping(now):
        return {"running": False}   # 止める指示を出した（スマホにも止まったと見せる）
    if widget.measuring(now):
        return {"running": True, "task": (autotimer.TASK_LABEL if widget.auto_id else widget.task) or "（タスク未選択）",
                "started": int((widget.started() or now) * 1000), "source": "widget"}
    try:
        with SessionLocal() as db:
            st = crud.state_view(db)
            task = st.get("current_task")
            if st.get("page") == "active" and task and st.get("start_time"):
                return {"running": True, "task": task.get("タスク") or "",
                        "started": int(float(st["start_time"]) * 1000), "source": "app"}
    except Exception:
        logger.exception("集中モードの状態を読めません（スマホには「計測なし」と見せます）")
    return {"running": False}


def pc_timer_stop() -> str:
    """スマホからの「PC の計測を止めて記録」。小窓なら指示を出して止める（/api/widget/command）、
    アプリの集中モードなら記録して終了"""
    if widget.measuring():
        widget.set_command(stop=True)
        return "widget"
    return "app" if _finish_focus("📱 スマホから終了") else ""


def _finish_focus(note: str) -> bool:
    """アプリの集中モードを、ここまでの分を記録して終える（スマホからの停止・ゲームを開いたとき）。終えたら True"""
    with SessionLocal() as db:
        row = crud.get_or_create_state(db)
        task = crud.state_to_dict(row, db).get("current_task")
        if row.page != "active" or not task:
            return False
        now = clock.now()
        sessions.record_session(db, category=task["カテゴリ"], content=task["タスク"],
                                minutes=focus_api.elapsed_minutes(row), end_ts=now.timestamp(),
                                note=note, now=now)
        crud.update_state(db, {"pending_review": None, "current_task": None, "start_time": None,
                               "page": "dashboard"})
        gate.publish_gate(db, now)
        db.commit()
        sessions.bump_record_rev()   # アプリの画面に「記録が増えた」と知らせる（widget/status の rev）
        return True


# ---------- ⏱ 自動のタイマー（services/autotimer。2026-11-19 依頼者の決定） ----------
def _timer_view(db: Session, now_ts: float) -> autotimer.TimerView:
    """小窓・アプリの集中モード・iPhone のタイマーの今の様子（自動のタイマーの判断に渡す）"""
    st = crud.state_view(db)
    focus = None
    if st.get("page") == "active" and st.get("current_task") and st.get("start_time"):
        focus = float(st["start_time"])
    alive = widget.alive(now_ts)
    return autotimer.TimerView(
        alive=alive, supports_auto=widget.supports_auto, running=alive and widget.running,
        auto_id=widget.auto_id if widget.running else "", awaiting=alive and widget.awaiting,
        started_at=widget.started(), last_ping=widget.last_ping or widget.closed_at, stopped_at=widget.stopped_at,
        focus_started_at=focus, phone_running=bool(gcal_sync.phone_timer_state().get("running")))


def autotimer_tick(now_ts: float | None = None) -> list[dict]:
    """自動のタイマーの判断を1回する（main が約5秒ごとに呼ぶ）。始める・止めるは小窓への指示（/api/widget/command）で伝える。
    手のタイマーをゲームで止めるときは、止めた理由と区切りの時刻（cut_at）を付ける：小窓は尋ねずに、
    cut_at までの分を手で止めたときと同じ道（POST /api/logs）で記録する"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    try:
        with SessionLocal() as db:
            acts = autotimer.tick(db, _timer_view(db, now_ts), now_ts)
            db.commit()
    except Exception:
        autotimer.forget_saved()   # 保存できなかった：次に DB から読み直す
        raise
    for a in acts:
        if a["do"] == "start":
            widget.set_command(start=autotimer.TASK_LABEL, auto={"id": a["id"], "started_at": a["started_at"]})
        elif a["do"] == "stop_auto":
            widget.set_command(stop=True, auto_stop=a["id"], auto_note=a.get("note", ""))
        elif a["do"] == "stop_manual":
            logger.info("ゲームを開いたので、小窓のタイマーを止めます（ゲームを開く前までの分を尋ねずに記録します）")
            widget.set_command(stop=True, record_reason=autotimer.REASONS.get(a["reason"], a["reason"]),
                               cut_at=a.get("cut_at"))
        elif a["do"] == "stop_focus":
            logger.info("ゲームを開いたので、アプリの集中モードを終えます（ここまでの分は記録します）")
            _finish_focus("🎮 ゲームを開いたため終了")
    return acts


# ---------- API ----------
def _auto_complete_while_running(task: str, observed_sec: int) -> None:
    """習慣を計測中で、今日の記録の合計＋この計測の分が規定時間（時間帯の長さ）に達したら、止める前でも自動で完了にする。
    この計測の分は「小窓の経過時間」「本体が確かめた時間」「今日の 0時以降」のいちばん短いもの
    （23:30 に始めた計測で今日の習慣を前日分込みで完了にしない・経過時間の偽装を数えない）。
    ふつうの習慣は、そのうちカメラで席にいた分だけを数える（services/presence。2026-11-10）"""
    now = clock.now()
    since_midnight = int((now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds())
    sec = min(widget.elapsed_sec, observed_sec, since_midnight)
    minutes = sec // 60
    if minutes <= 0:
        return
    with SessionLocal() as db:
        now_ts = now.timestamp()
        credited = presence.credited_minutes_for(db, now_ts - sec, now_ts, minutes, clock.today_str(now))
        # この計測はまだ記録になっていないので pending として足す（今日の記録の合計は quota が数える）
        if quota.auto_complete_habit_by_study(db, task, minutes, now, pending_credited=credited):
            gate.publish_gate(db, now)
            db.commit()


@router.post("/api/widget/ping")
def widget_ping(body: schemas.WidgetPing | None = None):
    """小窓からの生存通知。計測中なら task / elapsed_sec も届く（アプリのリアルタイム表示用）。
    返事は {"ok": true, "presence_warn": 注意, "presence_mode": 段階} （アプリからの指示は /api/widget/command で渡す）。
    presence_warn：計測中で、カメラで席にいた分として数えられていないとき（カメラが使えない・暗い・授業中など）の
    短い注意（services/presence.status_now。小窓が「記録中」の代わりに出す）。数えているとき・試運転中は空。
    presence_mode：在席判定の段階 off／trial（試運転）／on（本番）。trial のときは試運転が終わる日
    presence_from（YYYY-MM-DD。決まっていなければ空）も返す。小窓は「記録中」の横に出す"""
    body = body or schemas.WidgetPing()   # 中身のない ping も受け付ける
    widget.update(body, clock.timestamp())
    activity.note_timer(widget.running, widget.started())   # 勉強ではない状態の判定は、タイマーの間だけ
    # 自動の計測（services/autotimer）は本体が区間を決めて保留にするので、手のタイマーの区間（widget_sessions）には入れない
    if widget.running and not widget.auto_id:
        # 本体の時計で「ping が続いていた区間」を記録する（記録の分数を確かめるため：widget_sessions）
        observed = 0
        try:
            with SessionLocal() as db:
                widget_sessions.observe(db, widget.task, started_at=widget.started_at)
                observed = widget_sessions.observed_seconds(db)   # 余裕の秒数は足さない（確かめた時間だけ）
                db.commit()
        except Exception:
            logger.exception("小窓の計測区間の記録に失敗しました")   # 取り消された分はメモリにも残らない（widget_sessions）
        if widget.task:
            try:
                _auto_complete_while_running(widget.task, observed)
            except Exception:
                logger.exception("計測中の習慣の自動完了に失敗しました（次の ping でやり直します）")
    warn, mode, since = "", "", ""
    if widget.running:
        try:
            with SessionLocal() as db:
                st = presence.status_now(db)
                warn, mode = st["warn"], st["mode"]
                if mode == "trial":
                    since = presence.mode_info(crud.get_all_settings(db)).get("trial_until", "")
        except Exception:
            logger.exception("在席の確かめの様子を読めません（小窓には注意を出しません）")
    return {"ok": True, "presence_warn": warn, "presence_mode": mode, "presence_from": since}


# PC の計測の状態（pc_timer_state / pc_timer_stop）を渡すので、gcal_sync ではなくここに置く
# （gcal_sync が widget_api を読まないように。パスは以前と同じ）
@router.post("/api/gcal/import_phone")
def gcal_import_phone(db: Session = Depends(get_db)):
    """今すぐiPhone記録を取り込む（Apps Script の phone_sync を1回呼ぶ）"""
    gcal_sync.ensure_gcal_defaults(db)
    r = gcal_sync.phone_sync_once(db, pc_timer_state, pc_timer_stop)
    return {"ok": True, "added": r["added"], "timer": r["timer"]}


@router.post("/api/widget/state")
def widget_state(body: schemas.WidgetPing):
    """小窓の開始・終了・記録の直後に、状態をすぐ知らせる受け口。
    20秒ごとの ping（計測の確認・習慣の自動完了）を待たずに、アプリの表示が約1秒で変わる。
    古い状態（sent_at が前より小さい）は使わない。
    計測の確認（widget_sessions）には本体の時計で受け取った時刻を使う（小窓が送る時刻は使わない）：
    開始の知らせは区間の始まり、終了の知らせ（計測中→止まった）は区間の終わり。
    ちょうど25分で止めた計測が、最後の ping（20秒ごと）までの24分台で切り捨てられないように"""
    now = clock.timestamp()
    was_running = widget.running   # 終了の区間の終わりは observe_stop が「最後の ping から GAP_SEC 以内」で確かめる
    was_auto = bool(widget.auto_id)
    applied = widget.update(body, now)
    activity.note_timer(widget.running, widget.started(), now)
    # 自動の計測は手のタイマーの区間（widget_sessions）に入れない（始まり・終わりとも）
    manual = (body.running and not widget.auto_id) or (not body.running and was_running and not was_auto)
    if applied and manual:
        try:
            with SessionLocal() as db:
                if body.running:
                    widget_sessions.observe(db, widget.task, now, started_at=widget.started_at)
                else:
                    widget_sessions.observe_stop(db, now)
                db.commit()
        except Exception:
            logger.exception("小窓の計測区間の記録に失敗しました（次の知らせ・ping でやり直します）")
    return {"ok": True, "applied": applied}


@router.get("/api/widget/command")
def widget_command(ack: int | None = None):
    """小窓が1秒ごとに見に来る、アプリ・スマホからの指示 {id, start?: タスク名, stop?: true}。
    DB には触れない軽い受け口。ack（小窓が受け取った最後の番号）が来るまで同じ指示を渡す（WidgetState.take_command）。
    勉強ではない状態の判定のお知らせ（services/activity.widget_notice）があれば activity に付ける：
    記録だけ＝「合っていましたか」を聞く、本番＝全画面の表示。本番のときは stop の指示で1回だけ止める
    （手のタイマーは尋ねずに、止めた時刻までの分を記録する。判定した分は X なので数える分には入らない）"""
    notice = activity.widget_notice()
    if notice and _auto_notice(notice["id"]):
        notice = None   # 自動の計測の間の判定：全画面・質問は出さない（自動のタイマーが静かに止めて確認する）
    if notice and notice["block"] and widget.measuring() and activity.claim_stop(notice["id"]):
        widget.set_command(stop=True, record_reason=f"勉強ではない状態（{notice['kind_label']}）と判定した")
    out = widget.take_command(ack=ack)
    if notice:
        out["activity"] = notice
    r = autotimer.rev()
    if r:
        out["auto_rev"] = r   # 自動の計測の保留が変わった合図（小窓は /api/autotimer/pending を読み直す）
    return out


def _auto_notice(notice_id: str) -> bool:
    """勉強ではない状態の判定のお知らせが、自動の計測の間のものか（番号は "YYYY-MM-DD HH:MM"）"""
    try:
        ts = datetime.strptime(str(notice_id), "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        return False
    return autotimer.covers(ts)


@router.post("/api/widget/start")
def widget_start(body: schemas.WidgetStart | None = None):
    """アプリから小窓のタイマーを開始させる（習慣の全画面ロックの「小窓で開始」）。
    小窓が閉じていれば起動する。指示は小窓が起動後に /api/widget/command で受け取る（90秒で失効）"""
    task = (body.task if body else "").strip()
    if not task:
        raise HTTPException(status_code=422, detail="task を指定してください")
    if widget.measuring() and not widget.auto_id:
        raise HTTPException(status_code=409, detail=f"小窓は「{widget.task}」を計測中です")
    # 自動の計測の間なら、それを止めて（保留にして）手のタイマーに切り替える
    widget.set_command(start=task, replace_auto=bool(widget.measuring() and widget.auto_id))
    launched = widget_show()
    return {"ok": True, "task": task, "launched": not launched.get("already")}


@router.post("/api/widget/stop")
def widget_stop():
    """アプリから小窓のタイマーを止めて記録させる（画角外の習慣「終了」ボタン用。F22）。
    小窓は1秒ごとの問い合わせ（/api/widget/command）で stop を受け取り、通常の終了と同じ記録処理を行う"""
    if not widget.measuring():
        raise HTTPException(status_code=409, detail="小窓は計測していません")
    widget.set_command(stop=True)
    return {"ok": True, "task": widget.task}


@router.post("/api/widget/bye")
def widget_bye():
    widget.reset()
    widget.closed_at = clock.timestamp()   # 自動の計測はここで終わる（autotimer は閉じた時刻までを区間にする）
    activity.note_timer(False, None)
    return {"ok": True}


@router.get("/api/widget/status")
def widget_status():
    """alive に加えて、計測中なら started_at（始めた時刻・UNIX 秒）と「今この瞬間の経過秒」を返す。
    経過秒は floor(今 − started_at)。アプリは started_at から自分で数えると小窓と同じ秒で進む"""
    now = clock.timestamp()
    alive = widget.alive(now)
    # 止める指示を出した直後は「止まった」と見せる（小窓が指示を受け取って知らせるまでの間も、経過が進まないように）
    running = widget.shown_running(now)
    out = {
        "alive": alive,
        "running": running,
        "stopping": widget.stopping(now) and alive,
        # 止めたあと、小窓で「何をやったか」を選んでいる途中（アプリは「小窓で記録を選んでください」と出す）
        "awaiting": alive and not running and widget.awaiting,
        "task": (autotimer.TASK_LABEL if widget.auto_id else widget.task) if running else "",
        "elapsed_sec": widget.elapsed(now) if running else 0,
        "started_at": widget.started() if running else None,
        "source": "widget" if running else "",
        "auto": bool(running and widget.auto_id),   # 自動のタイマーが計測中（答えるまで何にも数えない）
        # 記録が増えるたびに変わる番号（小窓・スマホから止めて記録したとき、アプリが今日の勉強・習慣を読み直す合図）
        "rev": sessions.record_rev(),
    }
    # 小窓が動いていなければ、iPhone のタイマー（Apps Script 経由・約30秒ごと更新）を表示に使う
    if not running:
        ph = gcal_sync.phone_timer_state()
        if ph["running"]:
            out.update({"running": True, "task": "📱 " + ph["task"],
                        "elapsed_sec": ph["elapsed_sec"], "started_at": ph.get("started_at"),
                        "source": "phone"})
    return out


@router.post("/api/widget/show")
def widget_show():
    if widget.alive():
        return {"ok": True, "already": True}
    if not WIDGET_SCRIPT.exists():
        raise HTTPException(status_code=404, detail="quick_widget.py が見つかりません")
    # Python の選び方は launcher と同じ（appctl.widget_python：venv に PySide6 があれば venv、無ければ PATH の pythonw）
    subprocess.Popen([config.appctl().widget_python(), str(WIDGET_SCRIPT)], cwd=str(config.ROOT_DIR))
    return {"ok": True, "already": False}
