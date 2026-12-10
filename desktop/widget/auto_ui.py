# -*- coding: utf-8 -*-
"""⏱ 自動のタイマーの「何をしていましたか」の吹き出し（Qt）。文と選び方の決まりは auto.py。
フォーカスを取らない小さな窓を小窓の近くに出す（float_ui.FloatingCard）"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .auto import ask_body, ask_title, choices
from .float_ui import GAP, FloatingCard
from .style import ui_font

BUBBLE_W = 340
BUTTON_H = 32
HABIT_COLS = 2
AUTO_QSS = """
QWidget#autoAsk { background: #2c2c2e; border: 1px solid rgba(255,255,255,40); border-radius: 14px; }
QLabel { color: #ffffff; }
QLabel#autoAskBody { color: rgba(235,235,245,190); }
QLabel#autoAskHead { color: rgba(235,235,245,150); }
QPushButton { color: #ffffff; background: rgba(118,118,128,90); border: none; border-radius: 8px; padding: 6px 10px; }
QPushButton:hover { background: rgba(118,118,128,140); }
QPushButton#autoStudy { background: #0A84FF; }
QPushButton#autoStudy:hover { background: #3395FF; }
QPushButton#autoLater { background: transparent; color: rgba(235,235,245,150); }
"""


class AutoAskBubble(FloatingCard):
    """自動の計測の保留に答える吹き出し。on_answer(保留, choice, 習慣の名前)・on_later(保留)"""

    def __init__(self, on_answer, on_later):
        super().__init__("autoAsk", AUTO_QSS, BUBBLE_W)
        self._on_answer = on_answer
        self._on_later = on_later
        self.item = None
        self._key = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setFont(ui_font(14, True))
        lay.addWidget(self.title)
        self.body = QLabel()
        self.body.setObjectName("autoAskBody")
        self.body.setWordWrap(True)
        self.body.setFont(ui_font(12))
        lay.addWidget(self.body)
        self.buttons = QVBoxLayout()
        self.buttons.setSpacing(6)
        lay.addLayout(self.buttons)

    def _clear_buttons(self):
        def clear(layout):
            while layout.count():
                it = layout.takeAt(0)
                if it.widget() is not None:
                    it.widget().deleteLater()
                elif it.layout() is not None:
                    clear(it.layout())
        clear(self.buttons)

    def _button(self, text, name="", slot=None):
        b = QPushButton(text)
        b.setFont(ui_font(13, name == "autoStudy"))
        b.setFocusPolicy(Qt.NoFocus)
        b.setMinimumHeight(BUTTON_H)
        if name:
            b.setObjectName(name)
        if slot is not None:
            b.clicked.connect(slot)
        return b

    def show_item(self, item, habits, left, near):
        """保留 item を聞く（同じ中身なら作り直さない）。near（小窓）の上か下に出す"""
        key = (item.get("id"), tuple(habits), left, item.get("credited_estimate"))
        if key != self._key:
            self._key = key
            self.item = item
            self.title.setText(ask_title(item))
            self.body.setText(ask_body(item, left))
            self._clear_buttons()
            opts = choices(habits)
            top = QHBoxLayout()
            study = opts[0]
            top.addWidget(self._button(study[0], "autoStudy", lambda _c=False: self._answer("study", "")))
            no = opts[-1]
            top.addWidget(self._button(no[0], "", lambda _c=False: self._answer("no", "")))
            self.buttons.addLayout(top)
            hab = [o for o in opts if o[1] == "habit"]
            if hab:
                head = QLabel("今日の習慣")
                head.setObjectName("autoAskHead")
                head.setFont(ui_font(11))
                self.buttons.addWidget(head)
                grid = QGridLayout()
                grid.setSpacing(6)
                for i, (text, _c, name) in enumerate(hab):
                    grid.addWidget(self._button(text, "", lambda _c=False, n=name: self._answer("habit", n)),
                                   i // HABIT_COLS, i % HABIT_COLS)
                self.buttons.addLayout(grid)
            later = QHBoxLayout()
            later.addStretch(1)
            later.addWidget(self._button("あとで（アプリからも答えられます）", "autoLater",
                                         lambda _c=False: self._later()))
            self.buttons.addLayout(later)
            self.layout().activate()
            self.adjustSize()
        g, scr, x = self._near(near)
        y = g.bottom() + GAP
        if y + self.height() > scr.bottom() - GAP:
            y = g.top() - self.height() - GAP
        self.move(x, y)
        self._bring_front()

    def hide_item(self):
        self.item = None
        self._key = None
        self.hide()

    def _answer(self, choice, habit):
        item = self.item
        self.hide_item()
        if item is not None:
            self._on_answer(item, choice, habit)

    def _later(self):
        item = self.item
        self.hide_item()
        if item is not None:
            self._on_later(item)
