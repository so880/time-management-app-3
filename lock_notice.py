# -*- coding: utf-8 -*-
"""制限が始まる前のお知らせ（表示だけ。2026-11-07 依頼者の希望）。

ゲーム・制限のサイトを使っている最中に、制限が始まる少し前（policy.NOTICE_LEAD_MIN＝10分前・5分前）に
画面の上の中央へ小さなお知らせを出し、控えめなチャイム（約3秒）を鳴らす。残りが policy.COUNTDOWN_MIN（5分）以下になったら、
制限が始まる時刻まで小さな残り時間を出し続ける。

- 表示だけ：時間を延ばす・解除するボタンは無い。制限（blocker.py / site_blocker.py）の動きは変えない
- 入力を奪わない：ほかのアプリの入力（フォーカス）を取らず、クリックも下のアプリへそのまま通す
- 制限が始まる時刻は本体の判定 settings["gate_today"] の game_lock_at / site_lock_at（policy.next_lock_at）。
  ワーカーと同じく SQLite を読むだけ（policy.worker_lock_at。本体の API は呼ばない）
- 「使っている」の判定はワーカーと同じもの：ゲーム＝blocker.is_target に当たるプロセスが動いている、
  サイト＝最前面のウィンドウのタイトルが site_blocker のキーワードに当たる
- 起動: launcher.py / 見守りタスクが自動で起こす。停止: stop_all.bat all（ロックだけの stop_all では止めない）

試しに見る（DB を読まない。約90秒で「21:00 に終わる」までを10倍速で再現する）:
  pythonw lock_notice.py --demo          … ゲーム
  pythonw lock_notice.py --demo site     … サイト
"""
import argparse
import math
import sys
import tempfile
import time
import wave
from datetime import datetime, timedelta
from pathlib import Path

import psutil
from PySide6.QtCore import QEasingCurve, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

import appctl
import blocker        # ゲームの判定（is_target・block_names）を共有する
import site_blocker   # サイトの判定（site_keywords・title_hits・foreground_title）を共有する
import winapi         # Windows の API（ctypes の宣言はここだけ）

policy = appctl.import_policy()   # 制限が始まる時刻の判断（backend/app/policy.py）

SETTING_KEYS = tuple(dict.fromkeys(blocker.SETTING_KEYS + site_blocker.SETTING_KEYS))
LOG_NAME = "lock_notice.log"
_noted: set = set()


def _note_once(where: str, e: Exception) -> None:
    """表示まわりの失敗（お知らせが出ない・音が鳴らない）を、場所と種類ごとに1回だけ記録する
    （250ミリ秒ごとの処理で同じ行を増やさない。表示だけなので処理は続ける）"""
    key = (where, type(e).__name__)
    if key not in _noted:
        _noted.add(key)
        appctl.log(LOG_NAME, f"{where}に失敗しました（続けます）: {type(e).__name__}: {e}")


TICK_MS = 250                 # 残り時間の表示を秒の境目に合わせるため細かめに見る
READ_EVERY_SEC = 5            # 設定（SQLite）を読み直す間隔
SCAN_EVERY_SEC = 3            # 「使っているか」を見る間隔（制限の時刻が近いときだけ見る）
DEMO_SCALE = 10               # --demo の早送り（実際の1秒＝10秒）
DEMO_TOTAL_SEC = 90           # --demo で制限が始まるまでの実際の秒数
WORDS = {"game": ("ゲームの時間が終わります", "ゲーム終了まで"),
         "site": ("サイトの時間が終わります", "サイトの制限まで")}

# ===== 色（docs/DESIGN.md：Apple のダークのシステムカラー。制限中の意味はオレンジ） =====
FACE = QColor(28, 28, 30, 238)        # #1C1C1E をほんの少し透かす
HAIR = QColor(255, 255, 255, 34)      # 縁のごく細い線
TEXT = QColor(255, 255, 255)
SUB = QColor(235, 235, 245, 153)      # rgba(235,235,245,.6)
ORANGE = QColor("#FF9F0A")


# ======================= 使っているか =======================
def game_running(settings: dict) -> bool:
    """ブロッカーが止める対象のゲームが動いているか（判定は blocker.is_target と同じ）"""
    names = blocker.block_names(settings)
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            name = proc.info.get("name")
            if name and blocker.is_target(name, proc.info.get("exe") or "", names):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        except Exception as e:
            _note_once("ゲームの確認", e)
            continue
    return False


def site_in_front(settings: dict) -> bool:
    """最前面のウィンドウが制限のサイトか（判定は site_blocker と同じ）"""
    title = site_blocker.norm(site_blocker.foreground_title())
    return bool(title) and site_blocker.title_hits(title, site_blocker.site_keywords(settings))


# ======================= Windows の部品（ctypes の宣言は winapi.py） =======================
def foreground_area():
    """お知らせを置く範囲（Qt の座標）。最前面のウィンドウがある画面の、タスクバーを除いた範囲。
    最前面のウィンドウが画面全体を覆っている（全画面のゲーム・動画）ときは画面全体"""
    screen, full = QGuiApplication.primaryScreen(), False
    try:
        hwnd = winapi.foreground_window()
        info = winapi.monitor_info(hwnd)
        if info is not None:
            for s in QGuiApplication.screens():
                if s.name().lower() == info.szDevice.lower():
                    screen = s
                    break
            r = winapi.window_rect(hwnd)
            if r is not None:
                m = info.rcMonitor
                full = r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
    except Exception as e:
        _note_once("画面の範囲の確認", e)
    return screen.geometry() if full else screen.availableGeometry()


def keep_topmost(widget: QWidget) -> None:
    """最前面に置き直す（入力は奪わない：SWP_NOACTIVATE）"""
    try:
        winapi.set_topmost(int(widget.winId()))
    except Exception as e:
        _note_once("最前面への表示", e)


# ======================= 音 =======================
# 柔らかいチャイム（約3秒・音量控えめ）：「ド・ミ・ソ」と上がって、少し間をおいて上の「ド」で終わる
# （開始秒, 周波数 Hz, 音の大きさ）。どれも鐘のように静かに減っていく
CHIME_SEC = 3.0
CHIME_NOTES = ((0.00, 783.99, 0.16), (0.30, 987.77, 0.15), (0.60, 1174.66, 0.15), (1.20, 1567.98, 0.13))
CHIME_DECAY_SEC = 0.55        # 音が 1/e になるまでの秒（大きいほど長く響く）


def make_ping(path: Path) -> Path:
    """お知らせの音（CHIME_SEC 秒）を作る。外部のファイルを持たないため起動のたびに作る"""
    from array import array
    rate = 44100
    n = int(rate * CHIME_SEC)
    buf = [0.0] * n
    for start, freq, amp in CHIME_NOTES:
        i0 = int(start * rate)
        w1, w2 = 2 * math.pi * freq / rate, 2 * math.pi * freq * 2 / rate
        for k in range(n - i0):
            t = k / rate
            env = min(1.0, t / 0.008) * math.exp(-t / CHIME_DECAY_SEC)   # 8ms で立ち上がり、ゆっくり消える
            buf[i0 + k] += amp * env * (math.sin(w1 * k) + 0.12 * math.sin(w2 * k))
    fade = int(rate * 0.3)   # 最後の0.3秒で必ず0に（ぷつっと切れないように）
    for k in range(fade):
        buf[n - fade + k] *= 1.0 - k / fade
    pcm = array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in buf))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return path


def play_ping(path: Path | None) -> None:
    """鳴らして待たない（SND_ASYNC）。鳴らせなくても何もしない"""
    if path is None:
        return
    try:
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception as e:
        _note_once("お知らせの音", e)


# ======================= 表示 =======================
def _font(px: float, weight) -> QFont:
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Yu Gothic UI", "Meiryo"])
    f.setPixelSize(int(px))
    f.setWeight(weight)
    try:
        f.setFeature(QFont.Tag("tnum"), 1)   # 数字を等幅に（残り時間がずれない）
    except Exception as e:
        _note_once("数字の等幅の設定", e)
    return f


class Pill(QWidget):
    """画面の上の中央に出る小さなカプセル。入力を取らず、クリックは下へ通す"""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
                         | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.mode = None            # "notice" / "countdown" / None
        self.main = ""
        self.sub = ""
        self.f_main = _font(15, QFont.DemiBold)
        self.f_sub = _font(13, QFont.Normal)
        self.f_num = _font(15, QFont.DemiBold)
        self._top = 0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._step)
        self._anim.finished.connect(self._anim_done)
        self._hiding = False

    # --- 内容 ---
    def set_content(self, mode: str, main: str, sub: str) -> None:
        changed_size = mode != self.mode or (mode == "notice" and (main, sub) != (self.main, self.sub))
        self.mode, self.main, self.sub = mode, main, sub
        if changed_size or not self.isVisible():
            self._layout()
        self.update()

    def _size(self):
        if self.mode == "notice":
            w = 16 + 8 + 10 + QFontMetricsF(self.f_main).horizontalAdvance(self.main) + 10 \
                + QFontMetricsF(self.f_sub).horizontalAdvance(self.sub) + 20
            return int(math.ceil(w)), 44
        w = 14 + 8 + 8 + QFontMetricsF(self.f_sub).horizontalAdvance(self.main) + 8 \
            + QFontMetricsF(self.f_num).horizontalAdvance("00:00") + 16
        return int(math.ceil(w)), 32

    def _layout(self):
        w, h = self._size()
        geo = foreground_area()
        self._top = geo.top() + 12
        self.setGeometry(geo.center().x() - w // 2, self._top, w, h)

    # --- 出す・しまう（0.24秒。上から少し降りながら現れる） ---
    def appear(self) -> None:
        if self.isVisible() and not self._hiding:
            keep_topmost(self)
            return
        self._hiding = False
        self._layout()
        self.setWindowOpacity(0.0)
        self.show()
        keep_topmost(self)
        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def disappear(self) -> None:
        if not self.isVisible() or self._hiding:
            return
        self._hiding = True
        self._anim.stop()
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _step(self, v):
        self.setWindowOpacity(float(v))
        self.move(self.x(), int(self._top - 8 * (1.0 - float(v))))

    def _anim_done(self):
        if self._hiding:
            self.hide()
            self._hiding = False
            self.mode = None

    # --- 描く ---
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        hair = 1.0 / max(1.0, self.devicePixelRatioF())
        r = QRectF(self.rect()).adjusted(hair, hair, -hair, -hair)
        path = QPainterPath()
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
        p.fillPath(path, FACE)
        p.setPen(QPen(HAIR, hair))
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(ORANGE)
        left = 16 if self.mode == "notice" else 14
        p.drawEllipse(QRectF(left, r.center().y() - 4, 8, 8))
        x = left + 8 + (10 if self.mode == "notice" else 8)
        if self.mode == "notice":
            p.setFont(self.f_main)
            p.setPen(TEXT)
            mw = QFontMetricsF(self.f_main).horizontalAdvance(self.main)
            p.drawText(QRectF(x, 0, mw + 2, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.main)
            p.setFont(self.f_sub)
            p.setPen(SUB)
            p.drawText(QRectF(x + mw + 10, 0, self.width(), self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.sub)
        else:
            p.setFont(self.f_sub)
            p.setPen(SUB)
            mw = QFontMetricsF(self.f_sub).horizontalAdvance(self.main)
            p.drawText(QRectF(x, 0, mw + 2, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.main)
            p.setFont(self.f_num)
            p.setPen(TEXT)
            p.drawText(QRectF(x + mw + 8, 0, self.width(), self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.sub)
        p.end()


def hm_label(at: datetime, now: datetime) -> str:
    """制限が始まる時刻の表示。日付が変わる 0:00 は「24:00」と書く（今夜のことだと分かるように）"""
    if at.date() > now.date() and at.hour == 0 and at.minute == 0:
        return policy.END_OF_DAY
    return at.strftime("%H:%M")


def fmt_left(sec: float) -> str:
    """残り秒 → "4:59"（切り上げ。0 になる前に 0:00 を見せない）"""
    s = max(0, int(math.ceil(sec)))
    return f"{s // 60}:{s % 60:02d}"


# ======================= 判断と表示の切り替え =======================
class Controller:
    def __init__(self, pill: Pill, demo: str | None = None):
        self.pill = pill
        self.demo = demo
        self.settings = {}
        self.shown = set()           # 出したお知らせ (制限の時刻, 分)
        self.notice_until = 0.0      # お知らせを出しておく期限（time.monotonic）
        self.notice_text = None
        self._read_at = 0.0
        self._scan = {}              # gate → (見た時刻, 使っているか)
        self.ping = None
        try:
            self.ping = make_ping(Path(tempfile.gettempdir()) / "focuscafe_lock_ping.wav")
        except Exception as e:
            _note_once("お知らせの音の準備", e)
            self.ping = None
        self.t0 = time.monotonic()
        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)
        self.timer.start(TICK_MS)

    # --- 実際のデータ ---
    def _settings(self) -> dict:
        if time.monotonic() - self._read_at >= READ_EVERY_SEC:
            self._read_at = time.monotonic()
            fresh = appctl.read_settings(SETTING_KEYS)
            if fresh is not None:
                self.settings = fresh
        return self.settings

    def _in_use(self, gate: str) -> bool:
        seen = self._scan.get(gate)
        if seen and time.monotonic() - seen[0] < SCAN_EVERY_SEC:
            return seen[1]
        used = game_running(self.settings) if gate == "game" else site_in_front(self.settings)
        self._scan[gate] = (time.monotonic(), used)
        return used

    def candidates(self, now: datetime):
        """[(gate, 制限の時刻, 計画)]。使っていて、残りがお知らせの範囲にあるものだけ"""
        if self.demo:
            elapsed = time.monotonic() - self.t0
            lock_at = datetime.combine(now.date(), datetime.strptime(policy.GAME_WINDOW["end"], "%H:%M").time())
            sim_now = lock_at - timedelta(seconds=(DEMO_TOTAL_SEC - elapsed) * DEMO_SCALE)
            return [(self.demo, lock_at, policy.notice_plan(lock_at, sim_now, True, self.shown))]
        s = self._settings()
        out = []
        for gate in ("game", "site"):
            at = policy.worker_lock_at(s, gate)
            if at is None or (at - now).total_seconds() > max(policy.NOTICE_LEAD_MIN) * 60:
                continue   # 遠いうちは「使っているか」を調べない（負荷を上げない）
            out.append((gate, at, policy.notice_plan(at, now, self._in_use(gate), self.shown)))
        return out

    def tick(self):
        try:
            self._tick()
        except Exception as e:
            appctl.log(LOG_NAME, f"お知らせの処理でエラー（隠して続けます）: {type(e).__name__}: {e}")
            self.pill.disappear()

    def _tick(self):
        now = datetime.now()
        live = [(g, at, plan) for g, at, plan in self.candidates(now) if plan["remaining_sec"] is not None]
        if self.demo and time.monotonic() - self.t0 > DEMO_TOTAL_SEC + 2:
            QApplication.quit()
            return
        if not live:
            self.notice_until = 0.0
            self.pill.disappear()
            return
        gate, at, plan = min(live, key=lambda x: x[2]["remaining_sec"])   # 先に始まる方を出す
        mark = " · デモ" if self.demo else ""
        if plan["lead"] is not None:
            self.shown.add((at, plan["lead"]))
            minutes = int(math.ceil(plan["remaining_sec"] / 60))
            self.notice_text = (f"あと{minutes}分で{WORDS[gate][0]}", hm_label(at, now) + mark)
            self.notice_until = time.monotonic() + policy.NOTICE_SHOW_SEC
            play_ping(self.ping)
        if time.monotonic() < self.notice_until and self.notice_text:
            self.pill.set_content("notice", *self.notice_text)
            self.pill.appear()
        elif plan["countdown_sec"] is not None:
            self.pill.set_content("countdown", WORDS[gate][1], fmt_left(plan["countdown_sec"]))
            self.pill.appear()
        else:
            self.pill.disappear()
        if not self.demo:   # 古い記録を捨てる（1日中動かしても増え続けないように）
            self.shown = {k for k in self.shown if k[0] > now - timedelta(hours=1)}


def main() -> int:
    ap = argparse.ArgumentParser(description="制限が始まる前のお知らせ")
    ap.add_argument("--demo", nargs="?", const="game", choices=("game", "site"),
                    help="DB を読まずに約90秒で再現する（10倍速）")
    args = ap.parse_args()
    lock = None
    if not args.demo:
        lock = appctl.acquire_lock("lock_notice", wait_sec=0)   # 2つ目は起動しない
        if lock is None:
            return 0
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    pill = Pill()
    pill.controller = Controller(pill, args.demo)   # タイマーを生かしておく
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
