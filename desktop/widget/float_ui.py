# -*- coding: utf-8 -*-
"""小窓の近くに出す、フォーカスを取らない小さな窓の共通の部分（Qt）。
自動のタイマーの吹き出し（auto_ui）・勉強ではない状態の質問（notice_ui）・調整の合図の札（calib_ui）が使う。
作業中の窓を隠さない・入力を奪わない。ほかのアプリの窓には触れない（自分の窓を前に出すだけ）"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

GAP = 8   # 小窓・画面の端との間（px）


class FloatingCard(QWidget):
    """name：objectName（QSS で使う）、qss：見た目、width：幅（固定）"""

    def __init__(self, name, qss, width):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName(name)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(qss)
        self.setFixedWidth(width)

    def _near(self, near):
        """(小窓 near の枠, その画面の使える範囲, 小窓の中央にそろえて画面の中に収めた x)"""
        g = near.frameGeometry()
        scr = (near.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        x = min(max(scr.left() + GAP, g.center().x() - self.width() // 2), scr.right() - self.width() - GAP)
        return g, scr, x

    def _bring_front(self):
        if not self.isVisible():
            self.show()
        self.raise_()   # 前に出すだけ（activateWindow はしない：入力中のアプリからフォーカスを奪わない）
