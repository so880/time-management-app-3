# -*- coding: utf-8 -*-
"""ミニ表示（画面のふち）：大きさ・置き場所・乗せると開く動き・「ここにいます」の合図

判定は「マウスの位置を見る」が主。窓の出入り（enter/leave）はきっかけに使うだけ：
ほぼ透明（1/255）で前に出ない小さな窓は、Windows では出入りの知らせが来ない・大きさを変えた瞬間に
余計な「出た」が来ることがあり、それだけに頼ると上端に押し付けても開かないことがあった（2026-11-07）。
マウスの位置を見る（EDGE_POLL_MS ごと）のは画面のふちを出している間だけ。
"""
import math
import time

from PySide6.QtCore import QEasingCurve, QObject, QRect, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QCursor

from .clock import since_text
from .shapes import EDGE_BAND, EDGE_CONTENT_MS, EDGE_OPEN_BOX, EDGE_PANEL, EDGE_PEEK_PAD, EDGE_REST_PAD
from .style import make_anim, restart_anim

EDGE_POLL_MS = 50              # 帯の判定でマウスの位置を見る間隔（画面のふちのときだけ動かす）
EDGE_PASS_SPEED = 600.0        # これより速く横に動いている間（px/秒）は「通りすぎ」とみなして開かない
EDGE_OPEN_MS = 380             # 開く動き（少し行きすぎて戻る OutBack）
EDGE_CLOSE_MS = 280            # 戻る動き
EDGE_OPEN_OVERSHOOT = 1.2      # 行きすぎの量（約 5%）
EDGE_CLOSE_OVERSHOOT = 1.0     # 戻るときの行きすぎ（約 4%。ふちが一瞬細くなって落ち着く）
EDGE_HOVER_DELAY_MS = 100      # 通りすぎただけで開かないよう、少し止まってから開く
EDGE_LEAVE_DELAY_MS = 250      # かすめただけで閉じないよう、少し待ってから戻す
EDGE_CONTENT_DELAY_MS = 110    # 形が開き始めてから中身を出し始めるまで
EDGE_CONTENT_OUT_MS = 90       # 閉じるときに中身を消す長さ
EDGE_CLOSE_DELAY_MS = 60       # 中身が消え始めてから形を戻し始めるまで
EDGE_PEEK_MS = 560             # 合図（ミニにしたとき・30分ごと）の長さ
EDGE_PEEK_EVERY_SEC = 1800     # 30分ごと（ふちの線は1時間で端まで伸びるので、半分と満タンで合図）


def _single_shot(parent, slot):
    t = QTimer(parent)
    t.setSingleShot(True)
    t.timeout.connect(slot)
    return t


class EdgeController(QObject):
    """画面のふち（ミニ表示）の動きと置き場所。

    宿主（小窓）に求めるもの（コンストラクタで明示して受け取る）：
      win        … ふちを出す窓（QWidget。geometry / setGeometry / frameGeometry / setCursor を使う）
      card       … 描く部品（FaceCard。edge_lip_size(style) / set_edge_info(...)）
      active     … () -> bool：いま画面のふちか
      dragging   … () -> bool：掴んで動かしている途中か（その間は開かない）
      elapsed    … () -> int：経過秒
      task       … () -> str | None：タスク名
      start_at   … () -> float | None：始めた時刻
      mini_style … () -> str："edge"（時間つき）／"edge_thin"（線だけ）
      screen     … () -> QScreen：置いた画面（その上端の中央に付ける）
    """

    def __init__(self, win, card, *, active, dragging, elapsed, task, start_at, mini_style, screen):
        super().__init__(win)
        self.win = win
        self.card = card
        self._active = active
        self._dragging = dragging
        self._elapsed = elapsed
        self._task = task
        self._start_at = start_at
        self._mini_style = mini_style
        self._screen = screen
        # マウスを乗せると広がる（0=普段 〜 1=広がった）。フォーカスは取らない
        self.hover_t = 0.0
        self.hover_target = 0.0
        self._hover_anim = make_anim(self, self._on_hover_value, on_done=self._on_hover_done)
        self._hover_wait = _single_shot(self, self._hover_go)
        # 中身（3行）を形より少し遅れて出す
        self.content = 0.0
        self._content_anim = make_anim(self, self._on_content)
        self._content_wait = _single_shot(self, lambda: self._content_to(1.0, EDGE_CONTENT_MS))
        self._close_wait = _single_shot(self, self._close_go)
        # 「ここにいます」の合図（ミニにしたとき・30分ごとに1回だけ少しふくらむ）
        self.peek = 0.0
        self._peek_anim = make_anim(self, self._on_peek, EDGE_PEEK_MS, start=0.0, end=1.0, on_done=self._on_peek_done)
        self.mark = 0         # 何回目の 30分まで合図したか
        self.hot = None       # マウスが指している操作（'stop' / 'restore'）
        self._last = None     # 前に見たマウスの位置と時刻（通りすぎの判定）
        # 帯の上にマウスがあるかを短い間隔で見る（窓の外の帯でも開けるように。クリックは奪わない）
        self.poll = QTimer(self)
        self.poll.setInterval(EDGE_POLL_MS)
        self.poll.timeout.connect(self.hover_check)

    def sync_poll(self):
        """マウスの位置を見るのは画面のふちのときだけ"""
        if self._active():
            self.poll.start()
        else:
            self.poll.stop()

    def enter(self):
        """画面のふちになったとき：どこに小さくなったか分かるように1回だけ合図（30分ごとの合図は今から数える）"""
        self.mark = int(self._elapsed() // EDGE_PEEK_EVERY_SEC)
        QTimer.singleShot(0, self._peek_start)   # 置き場所に移ってから

    def reset_hover(self):
        """ホバーの動き（広がり・中身・合図）を全部止めて、閉じた状態に戻す"""
        self._hover_wait.stop()
        self._hover_anim.stop()
        self.hover_t = self.hover_target = 0.0
        self._content_wait.stop()
        self._close_wait.stop()
        self._content_anim.stop()
        self._peek_anim.stop()
        self.content = self.peek = 0.0
        self.hot = None
        self.win.unsetCursor()

    # ---- 大きさ・置き場所 ----
    def _rest_box(self, peek=False):
        lw, lh = self.card.edge_lip_size(self._mini_style())
        pw, ph = EDGE_PEEK_PAD if peek else EDGE_REST_PAD
        return int(math.ceil(lw)) + pw, int(math.ceil(lh)) + ph

    def _size(self):
        # 動きの間は大きめの透明なウィンドウの中で形だけを描く（1コマごとに窓の大きさを変えない）
        if (self.hover_t > 0.001 or self.content > 0.001
                or self._hover_anim.state() == QVariantAnimation.Running):
            return EDGE_OPEN_BOX
        if self._peek_anim.state() == QVariantAnimation.Running:
            return self._rest_box(peek=True)
        return self._rest_box()

    def _target(self, size):
        """置いた画面の作業領域の上端・中央に余白なしで付ける"""
        a = self._screen().availableGeometry()
        return a.left() + (a.width() - size[0]) // 2, a.top()

    def place(self):
        """上端の中央に、大きさを変えても中央のまま付ける（移動と大きさを1回で）"""
        w, h = self._size()
        x, y = self._target((w, h))
        if self.win.geometry().getRect() != (x, y, w, h):
            self.win.setGeometry(x, y, w, h)

    def push_info(self):
        self.card.set_edge_info(self._elapsed(), self._task(), self.hover_t, self.content, self.peek,
                                self.hot, since_text(self._start_at()))

    def tick(self, elapsed):
        """1秒ごと：時間を描き直し、30分ごとに1回だけ合図"""
        self.push_info()
        if self._hover_anim.state() != QVariantAnimation.Running:
            self.place()   # 時間つきのふちは 1時間を超えると桁が増えて少し広がる
        mark = int(elapsed // EDGE_PEEK_EVERY_SEC)
        if mark > self.mark:
            self.mark = mark
            self._peek_start()

    # ---- 乗せる場所の判定（2026-11-07：見えている形より広い帯で判定する） ----
    def _band_rect(self):
        """上端の中央の帯（画面の座標）。普段のふちより広く、開いた板の幅よりは狭い。
        画面のいちばん上の行（マウスを上へ押し付けたときの y）を必ず含める（作業領域が下から始まる場合も）"""
        screen = self._screen()
        a = screen.availableGeometry()
        top = min(a.top(), screen.geometry().top())
        bw, bh = EDGE_BAND
        return QRect(a.left() + (a.width() - bw) // 2, top, bw, (a.top() - top) + bh)

    def _cursor_inside(self):
        pos = QCursor.pos()
        if self._band_rect().contains(pos):
            return True
        g = self.win.frameGeometry()
        if self.hover_t > 0.5 or self.content > 0.01:
            # 開いている間は板の上（行きすぎの余白を除く）にいれば開いたまま
            pw, ph = EDGE_PANEL
            g = QRect(g.x() + int((g.width() - pw) / 2), g.y(), int(pw), int(ph))
        return g.contains(pos)

    def hover_check(self):
        """マウスが帯か形の上にあれば開く・なければ閉じる（どちらも少し待ってから。フォーカスは取らない）"""
        if not self._active() or self._dragging():
            return
        pos = QCursor.pos()
        now = time.monotonic()
        last = self._last
        self._last = (pos, now)
        want = 1.0 if self._cursor_inside() else 0.0
        if want and self.hover_t < 0.01 and last is not None:
            # 上端に沿ってすばやく通りすぎているだけなら開かない（止まりかけたら待ち時間を数え直す）
            dt = max(1e-3, now - last[1])
            if abs(pos.x() - last[0].x()) / dt > EDGE_PASS_SPEED:
                self.hover_target = 1.0
                self._hover_wait.start(EDGE_HOVER_DELAY_MS)
                return
        if want != self.hover_target:
            self.hover_target = want
            self._hover_wait.start(EDGE_HOVER_DELAY_MS if want else EDGE_LEAVE_DELAY_MS)

    def leave(self):
        """窓から出た：指していた操作の明るさを消してから、帯の判定にまとめる"""
        if self.hot:
            self.hot = None
            self.win.unsetCursor()
            self.push_info()
        self.hover_check()

    def set_hot(self, hot):
        """指しているボタンを明るくし、指の形のカーソルにする（フォーカスは取らない）"""
        if hot == self.hot:
            return
        self.hot = hot
        if hot:
            self.win.setCursor(Qt.PointingHandCursor)
        else:
            self.win.unsetCursor()
        self.push_info()

    def _hover_go(self):
        if self._active() and not self._dragging():
            self._hover_start()

    def _on_hover_value(self, v):
        if not self._active():
            return
        self.hover_t = float(v)
        self.push_info()   # 窓の大きさは変えず、形だけを描き直す

    # ---- 開く（形 → 少し遅れて中身）／戻る（中身を消しながら形を戻す） ----
    def _hover_start(self):
        opening = self.hover_target > 0.5
        dist = abs(self.hover_target - self.hover_t)
        if dist < 0.001 and abs(self.content - (1.0 if opening else 0.0)) < 0.001:
            return
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(EDGE_OPEN_OVERSHOOT if opening else EDGE_CLOSE_OVERSHOOT)
        base = EDGE_OPEN_MS if opening else EDGE_CLOSE_MS
        self._hover_anim.stop()
        self._hover_anim.setEasingCurve(curve)
        self._hover_anim.setStartValue(float(self.hover_t))
        self._hover_anim.setEndValue(float(self.hover_target))
        self._hover_anim.setDuration(max(120, int(base * min(1.0, dist))))
        self._close_wait.stop()
        if opening:
            self._peek_anim.stop()   # 合図の途中で乗せたら、合図はやめて開く
            self.peek = 0.0
            self._hover_anim.start()
            self.place()   # 先に開いたときの大きさの透明な窓にしてから形を伸ばす
            self._content_wait.start(EDGE_CONTENT_DELAY_MS if self.content < 0.01 else 0)
        else:
            # 中身を先に消し、少し遅れて形を戻す（文字が形に切られて見えないように）
            self._content_wait.stop()
            self._content_to(0.0, EDGE_CONTENT_OUT_MS)
            self._hover_anim.stop()
            self._close_wait.start(EDGE_CLOSE_DELAY_MS if self.content > 0.01 else 0)

    def _close_go(self):
        if self._active() and self.hover_target < 0.5:
            self._hover_anim.start()   # 開始値・曲線・長さは _hover_start で設定済み

    def _content_to(self, target, ms):
        if not self._active():
            return
        restart_anim(self._content_anim, self.content, target, ms * abs(target - self.content),
                     QEasingCurve.Linear)

    def _on_content(self, v):
        self.content = float(v)
        if self._active():
            self.push_info()

    def _on_hover_done(self):
        """形が戻りきったら、窓を普段の小さな大きさに戻す（形の外でクリックを邪魔しない）"""
        if self._active():
            if self.hover_target < 0.5:
                self.hover_t = 0.0
                self.content = 0.0
                self._content_anim.stop()
                self.push_info()
            self.place()

    # ---- 「ここにいます」の合図 ----
    def _peek_start(self):
        """ふちを一度だけ少しふくらませる（フォーカスは取らない。開いている間はしない）"""
        if not self._active() or self.hover_t > 0.001 or self.hover_target > 0.5:
            return
        self._peek_anim.stop()
        self._peek_anim.start()
        self.place()

    def _on_peek(self, v):
        self.peek = float(v)
        if self._active():
            self.push_info()

    def _on_peek_done(self):
        self.peek = 0.0
        if self._active():
            self.push_info()
            self.place()
