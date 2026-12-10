# -*- coding: utf-8 -*-
"""📷 在席の調整の合図の札（Qt）。文と出し方の決まりは calib.py。
フォーカスを取らない小さな窓を小窓の近くに出す（float_ui.FloatingCard）。
自動のタイマーの吹き出し・勉強ではない状態の質問が出ていれば、それと重ならない場所を選ぶ"""
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .calib import card_texts
from .float_ui import GAP, FloatingCard
from .style import ui_font

CARD_W = 320
CALIB_QSS = """
QWidget#calibCard { background: #2c2c2e; border: 1px solid rgba(255,255,255,40); border-radius: 14px; }
QWidget#calibCard[kind="redo"] { border: 1px solid #FF9F0A; }
QWidget#calibCard[kind="done"] { border: 1px solid #30D158; }
QLabel { color: #ffffff; }
QLabel#calibHead { color: rgba(235,235,245,160); }
QLabel#calibDetail { color: rgba(235,235,245,190); }
QLabel#calibNext { color: rgba(235,235,245,160); }
QLabel#calibNext[soon="true"] { color: #FF9F0A; }
QPushButton#calibClose { color: rgba(235,235,245,150); background: transparent; border: none; padding: 0 4px; }
QPushButton#calibClose:hover { color: #ffffff; }
"""


class CalibCard(FloatingCard):
    """調整の合図の札。on_close()：「×」で閉じた"""

    def __init__(self, on_close):
        super().__init__("calibCard", CALIB_QSS, CARD_W)
        self._on_close = on_close
        self._key = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 12)
        lay.setSpacing(4)
        top = QHBoxLayout()
        self.head = QLabel()
        self.head.setObjectName("calibHead")
        self.head.setWordWrap(True)
        self.head.setFont(ui_font(12, True))
        top.addWidget(self.head, 1)
        close = QPushButton("×")
        close.setObjectName("calibClose")
        close.setFont(ui_font(16))
        close.setFocusPolicy(Qt.NoFocus)
        close.setToolTip("この合図を閉じる（次の段階になるとまた出ます）")
        close.clicked.connect(self._close)
        top.addWidget(close, 0, Qt.AlignTop)
        lay.addLayout(top)
        self.action = QLabel()
        self.action.setWordWrap(True)
        self.action.setFont(ui_font(15, True))
        lay.addWidget(self.action)
        self.detail = QLabel()
        self.detail.setObjectName("calibDetail")
        self.detail.setWordWrap(True)
        self.detail.setFont(ui_font(12))
        lay.addWidget(self.detail)
        self.next = QLabel()
        self.next.setObjectName("calibNext")
        self.next.setWordWrap(True)
        self.next.setFont(ui_font(12))
        lay.addWidget(self.next)

    def show_cue(self, cue, near, avoid=()):
        """合図を出す（文が同じなら作り直さない）。near（小窓）の上か下、avoid（ほかの吹き出し）と重ならない所へ"""
        title, action, detail, nxt = card_texts(cue)
        key = (title, action, detail, nxt, bool(cue.get("soon")), str(cue.get("kind") or ""))
        if key != self._key:
            self._key = key
            self.setProperty("kind", str(cue.get("kind") or ""))
            self.next.setProperty("soon", "true" if cue.get("soon") else "false")
            self.style().unpolish(self)
            self.style().polish(self)
            self.next.style().unpolish(self.next)
            self.next.style().polish(self.next)
            self.head.setText(title)
            self.action.setText(action)
            self.detail.setText(detail)
            self.detail.setVisible(bool(detail))
            self.next.setText(nxt)
            self.next.setVisible(bool(nxt))
            self.layout().activate()
            self.adjustSize()
        self._place(near, [w.frameGeometry() for w in avoid if w is not None and w.isVisible()])
        self._bring_front()

    def _place(self, near, others):
        g, scr, x = self._near(near)
        w, h = self.width(), self.height()
        side_x = g.left() - w - GAP if g.left() - w - GAP >= scr.left() else g.right() + GAP
        cands = [QRect(x, g.top() - h - GAP, w, h),       # 小窓の上
                 QRect(x, g.bottom() + GAP, w, h),        # 小窓の下
                 QRect(side_x, g.top(), w, h)]            # 小窓の横
        inside = [r for r in cands if scr.contains(r)]
        free = [r for r in inside if not any(r.intersects(o) for o in others)]
        r = (free or inside or cands)[0]
        self.move(r.x(), r.y())

    def hide_cue(self):
        self._key = None
        self.hide()

    def _close(self):
        self.hide_cue()
        self._on_close()
