# -*- coding: utf-8 -*-
"""📏 記録したあとの「計測 ○分のうち、数えたのは ○分。数えなかった内訳：…」の札（Qt）。
面の1行には入りきらないので、数えなかった分があるときだけ小窓の近くに出す（2026-12-01）。
文は本体の POST /api/logs の返事 counted.text（services/counting.summary）をそのまま出す（session.counted_note）。
フォーカスを取らない（float_ui.FloatingCard）。「×」か、次に計測を始めたときに消える"""
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .float_ui import GAP, FloatingCard
from .style import ui_font

CARD_W = 320
COUNTED_QSS = """
QWidget#countedCard { background: #2c2c2e; border: 1px solid #FF9F0A; border-radius: 14px; }
QLabel { color: #ffffff; }
QLabel#countedHead { color: rgba(235,235,245,160); }
QLabel#countedHint { color: rgba(235,235,245,160); }
QPushButton#countedClose { color: rgba(235,235,245,150); background: transparent; border: none; padding: 0 4px; }
QPushButton#countedClose:hover { color: #ffffff; }
"""
HINT = "数えるのは席にいた時間だけです（理由ごとの時間は、アプリの「その他 › 在席判定」でも見られます）"


class CountedCard(FloatingCard):
    def __init__(self):
        super().__init__("countedCard", COUNTED_QSS, CARD_W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 12)
        lay.setSpacing(4)
        top = QHBoxLayout()
        self.head = QLabel()
        self.head.setObjectName("countedHead")
        self.head.setWordWrap(True)
        self.head.setFont(ui_font(12, True))
        top.addWidget(self.head, 1)
        close = QPushButton("×")
        close.setObjectName("countedClose")
        close.setFont(ui_font(16))
        close.setFocusPolicy(Qt.NoFocus)
        close.setToolTip("閉じる")
        close.clicked.connect(self.hide)
        top.addWidget(close, 0, Qt.AlignTop)
        lay.addLayout(top)
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setFont(ui_font(14, True))
        lay.addWidget(self.body)
        self.hint = QLabel(HINT)
        self.hint.setObjectName("countedHint")
        self.hint.setWordWrap(True)
        self.hint.setFont(ui_font(12))
        lay.addWidget(self.hint)

    def show_text(self, title, text, near, avoid=(), hint=None):
        """title（「数学」を記録しました 等）と text（内訳の文）を、near（小窓）の上か下に出す。hint で下の小さな文を変える"""
        self.head.setText(title)
        self.body.setText(text)
        self.hint.setText(hint or HINT)
        # 折り返す文の高さは幅から決める（adjustSize だけでは最後の行が切れることがある）
        self.layout().activate()
        self.setFixedHeight(self.layout().totalHeightForWidth(CARD_W))
        g, scr, x = self._near(near)
        w, h = self.width(), self.height()
        others = [o.frameGeometry() for o in avoid if o is not None and o.isVisible()]
        cands = [QRect(x, g.bottom() + GAP, w, h), QRect(x, g.top() - h - GAP, w, h)]   # 小窓の下・上
        inside = [r for r in cands if scr.contains(r)]
        free = [r for r in inside if not any(r.intersects(o) for o in others)]
        r = (free or inside or cands)[0]
        self.move(r.x(), r.y())
        self._bring_front()
