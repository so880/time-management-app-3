"""小窓（quick_widget.py）の最新の状態と、小窓への指示（メモリだけ。本体を再起動すると消える）。

widget_api（小窓とのやり取りの API）と focus_api（集中モードを始める口）の両方が読むので、API の外に置く
（2026-12-01：小窓の手のタイマーの計測中は集中モードを始めない・集中モード中は小窓を始めない、のため）。
中身は widget_api から移しただけ（widget_api.widget も同じもの）。
"""
import itertools
import math
import threading
import time
from datetime import datetime

from . import clock, schemas, sessions

WIDGET_ALIVE_SEC = 60     # 最後の ping からこれ以内なら小窓は動いている
WIDGET_COMMAND_TTL = 90   # アプリからの指示の有効期限（秒）
STALE_WINDOW_SEC = 300   # これ以内に作られた古い状態は、新しい状態を上書きしない
# 指示の番号。本体を再起動しても前の番号と重ならないよう、起動した時刻（ミリ秒）から数える
_COMMAND_IDS = itertools.count(int(time.time() * 1000))
_NO_COMMAND = {"id": 0, "start": "", "stop": False, "at": 0.0, "auto": None, "auto_stop": "", "replace_auto": False,
               "record_reason": "", "cut_at": None, "auto_note": "", "resume": False}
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
            # 最後に出した開始の指示 {id, task, at, auto, done}。小窓が受け取った（ack・古い小窓には渡した）・
            # 計測を始めた・別の指示で置き換えたら done。done にならないまま期限が過ぎたら「始まりませんでした」（start_failed）
            self.start_sent: dict | None = None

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

    def start_failed(self, now: float | None = None) -> dict | None:
        """人が頼んだ開始の指示（アプリ・スマホのホーム）が、小窓に届かないまま期限（WIDGET_COMMAND_TTL）を過ぎたか。
        過ぎていれば {task, at}（at＝頼んだ時刻）。自動のタイマーの開始は自動のタイマーが扱うので出さない"""
        now = clock.timestamp() if now is None else now
        s = self.start_sent
        if not s or s["done"] or s["auto"] or now - s["at"] < WIDGET_COMMAND_TTL:
            return None
        return {"task": s["task"], "at": s["at"]}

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
            if body.running and self.start_sent:
                self.start_sent["done"] = True   # 計測が始まった（開始の指示は届いた）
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
                if ack is not None and ack == c["id"]:
                    self._mark_start_done(c["id"])   # 小窓が受け取った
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
                    if c.get("resume"):
                        out["resume"] = True   # 席を離れて止めた：小窓は同じ項目を選んだままにする（▶ で続きから）
            if not out or ack is None:
                if out.get("start") and ack is None:
                    self._mark_start_done(c["id"])   # ack を送らない古い小窓には渡した時点で届いたとみなす
                self._command = dict(_NO_COMMAND)
            else:
                out["id"] = c["id"]
        return out

    def _mark_start_done(self, command_id: int) -> None:
        if self.start_sent and self.start_sent["id"] == command_id:
            self.start_sent["done"] = True

    def set_command(self, **kw) -> None:
        """新しい指示で前の指示を置き換える（後から頼んだほうだけが残る：止めてと頼んだら、待っている開始は捨てる）"""
        with self._lock:
            now = clock.timestamp()
            cid = next(_COMMAND_IDS)
            # 開始の指示を覚える（届かずに失効したら start_failed）。別の指示で置き換えたら、前の開始は取りやめ
            self.start_sent = ({"id": cid, "task": kw["start"], "at": now, "auto": bool(kw.get("auto")), "done": False}
                               if kw.get("start") else None)
            self._command = {"id": cid, "start": kw.get("start") or "",
                             "stop": bool(kw.get("stop")), "at": now, "auto": kw.get("auto"),
                             "auto_stop": kw.get("auto_stop") or "", "replace_auto": bool(kw.get("replace_auto")),
                             "record_reason": kw.get("record_reason") or "", "cut_at": kw.get("cut_at"),
                             "auto_note": kw.get("auto_note") or "", "resume": bool(kw.get("resume"))}
            if kw.get("stop"):
                self.stop_requested_at = now
            if kw.get("start"):
                self.stop_requested_at = None


widget = WidgetState()


# ---------- 本体が手のタイマーを止めた最後の知らせ（2026-12-01。アプリの「続きから始める」に使う） ----------
_last_stop: dict = {"value": None}
_stop_lock = threading.Lock()


def note_stop(reason: str, task: str, category: str, cut_at: float, source: str) -> None:
    """本体が手のタイマー（小窓・集中モード）を止めた：理由・項目・止めた時刻を覚える（メモリだけ）"""
    with _stop_lock:
        _last_stop["value"] = {"reason": reason, "task": task, "category": category, "cut_at": float(cut_at),
                               "at_hm": datetime.fromtimestamp(float(cut_at)).strftime("%H:%M"),
                               "source": source, "noted_at": clock.timestamp()}


def last_stop() -> dict | None:
    with _stop_lock:
        v = _last_stop["value"]
        return dict(v) if v else None


def forget_stop() -> None:
    with _stop_lock:
        _last_stop["value"] = None


# ---------- 小窓で始めたシートのやること（2026-12-03 第2段階。メモリだけ） ----------
# アプリのシートの行の ▶（/api/widget/start に sheet_task_id）で始めたとき、その名前と ID を覚え、
# 同じ名前の記録（POST /api/logs）が届いたら、その ID で結び付ける（sessions.record_session → services/sheet_time）。
# 本体を再起動すると消える：そのときは名前の一致（今日やる分）で結び付く
SHEET_PICK_TTL_SEC = 9 * 3600   # 1件の記録の上限（8時間）より少し長く
_sheet_pick: dict = {"value": None}


def remember_sheet_pick(task: str, sheet_task_id: str, via: str = "sheet_row") -> None:
    with _stop_lock:
        _sheet_pick["value"] = ({"task": task, "id": sheet_task_id, "via": via, "at": clock.timestamp()}
                                if sheet_task_id else None)


def take_sheet_pick(content: str) -> tuple[str, str]:
    """記録の項目の名前が、覚えている開始の名前と同じなら (ID, started_via) を返して忘れる。違えば ("", "")"""
    with _stop_lock:
        v = _sheet_pick["value"]
        if not v or clock.timestamp() - v["at"] > SHEET_PICK_TTL_SEC or v["task"] != content:
            return "", ""
        _sheet_pick["value"] = None
        return v["id"], v["via"]


def peek_sheet_pick(content: str) -> str:
    """記録の前に（「疲れた」を押したとき）、いまの計測のシートのやることの ID を見る（忘れない）。違えば空"""
    with _stop_lock:
        v = _sheet_pick["value"]
        if not v or clock.timestamp() - v["at"] > SHEET_PICK_TTL_SEC or v["task"] != content:
            return ""
        return v["id"]
