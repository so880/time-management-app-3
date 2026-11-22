# -*- coding: utf-8 -*-
"""勉強ではない状態の判定の表示（Qt）：記録だけの段階の小さな質問（AskBubble）と、本番の全画面の表示（BlockOverlay）。
文と出し方の決まりは notice.py。ほかのアプリの窓には触れない（自分の窓を前に出すだけ）"""
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .notice import ask_text, block_texts, close_wait_text
from .style import ui_font

BUBBLE_W = 300
BUBBLE_QSS = """
QWidget#askBubble { background: #2c2c2e; border: 1px solid rgba(255,255,255,40); border-radius: 12px; }
QLabel { color: #ffffff; }
QPushButton { color: #ffffff; background: rgba(118,118,128,90); border: none; border-radius: 8px; padding: 6px 14px; }
QPushButton:hover { background: rgba(118,118,128,140); }
"""
OVERLAY_QSS = """
QWidget#blockOverlay { background: #101012; }
QLabel#blockTitle { color: #ffffff; }
QLabel#blockBody, QLabel#blockWait { color: rgba(235,235,245,190); }
QPushButton { color: #ffffff; background: #0A84FF; border: none; border-radius: 10px; padding: 10px 28px; }
QPushButton:disabled { background: rgba(118,118,128,90); color: rgba(235,235,245,120); }
QPushButton#blockWrong { background: rgba(118,118,128,110); }
"""


class AskBubble(QWidget):
    """記録だけの段階：「合っていましたか（はい／いいえ）」。フォーカスを取らない小さな窓（小窓の近くに出す）"""

    def __init__(self, on_answer):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("askBubble")
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(BUBBLE_QSS)
        self.setFixedWidth(BUBBLE_W)
        self._on_answer = on_answer
        self._id = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setFont(ui_font(13))
        lay.addWidget(self.text)
        row = QHBoxLayout()
        row.addStretch(1)
        for label, value in (("はい", "yes"), ("いいえ", "no")):
            b = QPushButton(label)
            b.setFont(ui_font(13))
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _c=False, v=value: self._answer(v))
            row.addWidget(b)
        lay.addLayout(row)

    def ask(self, notice, near):
        """near（小窓）の上か下に出す"""
        self._id = str(notice["id"])
        self.text.setText(ask_text(notice))
        self.adjustSize()
        g = near.frameGeometry()
        scr = (near.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        x = min(max(scr.left() + 8, g.center().x() - self.width() // 2), scr.right() - self.width() - 8)
        y = g.top() - self.height() - 8
        if y < scr.top() + 8:
            y = g.bottom() + 8
        self.move(x, y)
        self.show()
        self.raise_()   # 前に出すだけ（activateWindow はしない：入力中のアプリからフォーカスを奪わない）

    def _answer(self, value):
        nid, self._id = self._id, None
        self.hide()
        if nid:
            self._on_answer(nid, value)


class _ScreenCover(QWidget):
    """1つの画面を覆う窓。主な画面のものだけに文とボタンを置く"""

    def __init__(self, owner, screen, main):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.owner = owner
        self.setObjectName("blockOverlay")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(OVERLAY_QSS)
        self.setGeometry(screen.geometry())
        self.title = self.body = self.wait = self.close_btn = self.wrong_btn = None
        if not main:
            return
        lay = QVBoxLayout(self)
        lay.addStretch(2)
        self.title = QLabel()
        self.title.setObjectName("blockTitle")
        self.title.setFont(ui_font(40, bold=True))
        self.title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        self.body = QLabel()
        self.body.setObjectName("blockBody")
        self.body.setFont(ui_font(20))
        self.body.setAlignment(Qt.AlignCenter)
        self.body.setWordWrap(True)
        lay.addSpacing(18)
        lay.addWidget(self.body)
        lay.addSpacing(28)
        self.wait = QLabel()
        self.wait.setObjectName("blockWait")
        self.wait.setFont(ui_font(16))
        self.wait.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.wait)
        row = QHBoxLayout()
        row.addStretch(1)
        self.close_btn = QPushButton("閉じる")
        self.close_btn.setFont(ui_font(18, bold=True))
        self.close_btn.clicked.connect(lambda: owner.close_all(False))
        self.wrong_btn = QPushButton("判定が違っていた（記録だけ・取り消しません）")
        self.wrong_btn.setObjectName("blockWrong")
        self.wrong_btn.setFont(ui_font(15))
        self.wrong_btn.clicked.connect(lambda: owner.close_all(True))
        row.addWidget(self.close_btn)
        row.addSpacing(16)
        row.addWidget(self.wrong_btn)
        row.addStretch(1)
        lay.addSpacing(14)
        lay.addLayout(row)
        lay.addStretch(3)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.owner.can_close():
            self.owner.close_all(False)
            return
        e.accept()   # ほかのキーは下のアプリへ渡さない（隠している間に入力されないように）

    def closeEvent(self, e):
        # Alt+F4 などで閉じられないように（閉じられる時間になってから、ボタン・Esc で閉じる）
        if self.owner.can_close() or self.owner.closing:
            e.accept()
        else:
            e.ignore()


class BlockOverlay:
    """本番：全部の画面を覆う大きな表示。閉じられるのは close_sec 秒たってから（ボタン・Esc）。
    「判定が違っていた」は答え（no）を記録するだけで、判定・タイマー・数え方は変えない"""

    def __init__(self, on_wrong):
        self._on_wrong = on_wrong
        self.covers = []
        self.notice = None
        self.shown_at = 0.0
        self.close_sec = 10
        self.closing = False
        self._tick = QTimer()
        self._tick.setInterval(250)
        self._tick.timeout.connect(self._update_wait)

    def showing(self):
        return bool(self.covers)

    def show(self, notice):
        self.close_all(False, forced=True)
        self.notice = notice
        self.close_sec = max(0, int(notice.get("close_sec") or 10))
        self.shown_at = time.monotonic()
        title, body = block_texts(notice)
        primary = QGuiApplication.primaryScreen()
        for scr in QGuiApplication.screens():
            c = _ScreenCover(self, scr, scr is primary)
            if c.title is not None:
                c.title.setText(title)
                c.body.setText(body)
            self.covers.append(c)
            c.show()
            c.raise_()
        main = next((c for c in self.covers if c.title is not None), None)
        if main is not None:
            main.activateWindow()   # 自分の窓に入力を向ける（隠している間に下のアプリへ入力されないように）
        self._update_wait()
        self._tick.start()

    def can_close(self):
        return self.showing() and time.monotonic() - self.shown_at >= self.close_sec

    def _update_wait(self):
        left = self.close_sec - (time.monotonic() - self.shown_at)
        for c in self.covers:
            if c.wait is not None:
                c.wait.setText(close_wait_text(left))
                c.close_btn.setEnabled(left <= 0)
                c.wrong_btn.setEnabled(left <= 0)

    def close_all(self, wrong, forced=False):
        if not self.covers or not (forced or self.can_close()):
            return
        self._tick.stop()
        self.closing = True
        notice = self.notice
        for c in self.covers:
            c.close()
            c.deleteLater()
        self.covers = []
        self.closing = False
        self.notice = None
        if wrong and notice and not forced:
            self._on_wrong(str(notice["id"]))
