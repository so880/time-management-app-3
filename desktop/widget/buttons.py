# -*- coding: utf-8 -*-
"""面の上の押せる部品（どれもフォーカスを取らない）：丸いスタート／ストップのボタン・タスクのカプセル"""
from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPolygonF
from PySide6.QtWidgets import QAbstractButton

from .style import (
    ACTION_BLUE, FACE_FILL, FACE_FILL_DIM, FACE_FILL_HOVER, STOP_GRAY, TEXT, TEXT_SUB, draw_text, lerp, make_anim,
    make_pen, mix, new_painter, restart_anim, text_width, ui_font,
)


class FaceButton(QAbstractButton):
    """フォーカスを取らない・指の形のカーソル・乗せると描き直すボタン（中身は子クラスが描く）"""

    def __init__(self, parent=None, tip=""):
        super().__init__(parent)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        if tip:
            self.setToolTip(tip)

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


class PlayButton(FaceButton):
    """丸いスタート／ストップのボタン。run（0=止まっている〜1=記録中）で ▶ が ■ に形を変え、
    押している間は少し縮む（押した手応え）"""

    # ▶ と ■ を同じ4点で表し、途中は点を動かして形を変える
    _PLAY = [(-0.40, -0.50), (0.55, 0.0), (0.55, 0.0), (-0.40, 0.50)]
    _STOP = [(-0.40, -0.40), (0.40, -0.40), (0.40, 0.40), (-0.40, 0.40)]

    def __init__(self, parent=None):
        super().__init__(parent, "スタート／ストップ")
        self.run = 0.0
        self._press = 0.0
        self._press_anim = make_anim(self, self._on_press)

    def _on_press(self, v):
        self._press = float(v)
        self.update()

    def _press_to(self, target, ms, curve):
        restart_anim(self._press_anim, self._press, target, ms, curve)

    def set_run(self, v):
        self.run = max(0.0, min(1.0, float(v)))
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_to(1.0, 90, QEasingCurve.OutCubic)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_to(0.0, 220, QEasingCurve.OutBack)
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e):
        p = new_painter(self)
        w, h = float(self.width()), float(self.height())
        d = min(w, h) * (1.0 - 0.08 * self._press)
        cx, cy = w / 2, h / 2
        t = self.run
        # 止まっている間：青（主な操作）。記録中：灰色の丸に白い ■（止める操作は目立たせすぎない）
        bg = mix(ACTION_BLUE, STOP_GRAY, t)
        if self.underMouse():
            bg = bg.lighter(112)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawEllipse(QRectF(cx - d / 2, cy - d / 2, d, d))
        # ▶ は見た目の中心に少し右へ
        s = d * 0.36
        pts = [QPointF(cx + s * (lerp(a[0], b[0], t) + 0.06 * (1 - t)), cy + s * lerp(a[1], b[1], t))
               for a, b in zip(self._PLAY, self._STOP)]
        p.setPen(make_pen(QColor(255, 255, 255), d * 0.05, join=Qt.RoundJoin))
        p.setBrush(QColor(255, 255, 255))
        p.drawPolygon(QPolygonF(pts))


class TaskPill(FaceButton):
    """選んだタスクの丸い「カプセル」。押すとタスクを選ぶ板が開く（計測中は名前を出すだけ）"""

    def __init__(self, parent=None):
        super().__init__(parent, "タスクを選ぶ")
        self.task = None
        self.open = False

    def set_task(self, task):
        self.task = task
        self.update()

    def set_open(self, on):
        self.open = bool(on)
        self.update()

    def face_text(self):
        return self.task or "タスクを選ぶ"

    def face_need_width(self):
        """カプセルに名前がちょうど収まる幅（基準の大きさ。呼ぶ側で上限をかける）"""
        return text_width(ui_font(13, True), self.face_text()) + 12 + 8 + 10 + 10

    def paintEvent(self, _e):
        p = new_painter(self)
        r = QRectF(self.rect())
        k = r.height() / 28.0
        running = not self.isEnabled()   # 計測中は選べない（名前を出すだけ）
        hover = (self.underMouse() or self.open) and not running
        p.setPen(Qt.NoPen)
        p.setBrush(FACE_FILL_HOVER if hover else (FACE_FILL_DIM if running else FACE_FILL))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        f = ui_font(max(9, round(13 * k)), True)
        x = 12 * k
        right = r.width() - (12 + 10 + 6) * k if not running else r.width() - 12 * k
        draw_text(p, x, r.height() / 2, self.face_text(), f, TEXT if self.task else TEXT_SUB, max_w=right - x)
        if not running:
            # 開く印（開いている間は上向き）
            p.setPen(make_pen(TEXT_SUB, 1.6 * k, cap=Qt.RoundCap, join=Qt.RoundJoin))
            cx, cy = r.width() - 16 * k, r.height() / 2
            d = -1 if self.open else 1
            p.drawPolyline(QPolygonF([QPointF(cx - 4 * k, cy - 2 * k * d), QPointF(cx, cy + 2 * k * d),
                                      QPointF(cx + 4 * k, cy - 2 * k * d)]))


class TiredButton(FaceButton):
    """「疲れた」の小さなカプセル（計測中だけ面に出す。押したあとしばらくは「取り消す」。2026-12-03）。
    形・色はタスクのカプセルと同じ（面の上の押せる部分の塗り）"""

    def __init__(self, parent=None, tip=""):
        super().__init__(parent, tip)
        self.text = ""

    def set_text(self, text):
        if text != self.text:
            self.text = text
            self.update()

    @staticmethod
    def need_width(labels, h=28.0):
        """どの文でも同じ幅（押したあと幅が変わらない）。基準の大きさ"""
        k = h / 28.0
        return max(text_width(ui_font(max(9, round(12 * k)), True), t) for t in labels) + 20 * k

    def paintEvent(self, _e):
        p = new_painter(self)
        r = QRectF(self.rect())
        k = r.height() / 28.0
        p.setPen(Qt.NoPen)
        p.setBrush(FACE_FILL_HOVER if self.underMouse() else FACE_FILL)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        f = ui_font(max(9, round(12 * k)), True)
        tw = text_width(f, self.text)
        draw_text(p, (r.width() - tw) / 2, r.height() / 2, self.text, f, TEXT, max_w=r.width() - 8 * k)
