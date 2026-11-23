# -*- coding: utf-8 -*-
"""置き場所（右上・左上・上の中央・下の中央・右の中央）・置いた画面（複数のモニター）と、
掴んで動かしている間の行き先の候補"""
from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QWidget

from .geometry import (
    DOCK_ANCHOR, DOCK_LABEL, DOCK_MARGIN, DOCK_SHAPE, FACE_PAD, FACE_RADIUS, FACE_SIZE, SHAPE_LABEL, clamp_into,
    dock_positions, face_box, nearest_rect,
)
from .state import DOCKS
from .style import ACTION_BLUE, TEXT, TEXT_SUB, alpha, draw_centered_text, make_pen, new_painter, ui_font


# ===== 画面（モニター）の選び方。小窓・板・候補の枠はすべてここで選ぶ =====
def _rect_tuple(r: QRect):
    return r.x(), r.y(), r.width(), r.height()


def screen_at(point: QPoint):
    """点がある画面。どの画面にも入っていなければ（モニターの隙間）作業領域の中心がいちばん近い画面、
    画面が1つも取れなければ主画面"""
    screen = QGuiApplication.screenAt(point)
    if screen is not None:
        return screen
    screens = QGuiApplication.screens()
    i = nearest_rect((point.x(), point.y()), [_rect_tuple(s.availableGeometry()) for s in screens])
    return screens[i] if i is not None else QGuiApplication.primaryScreen()


def screen_named(name):
    """名前（QScreen.name()）の画面。見つからなければ None（モニターを外した等）"""
    if not name:
        return None
    return next((s for s in QGuiApplication.screens() if s.name() == name), None)


class DockGhosts(QWidget):
    """掴んで動かしている間だけ出す、行き先の候補。置き場所ごとに「離すとこの形になる」薄い枠と形の名前を描き、
    指している候補を青で強調する。マウス・入力は受け取らない（下のアプリにも小窓にも影響しない）"""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.NoDropShadowWindowHint | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.targets = {}
        self.hot = None

    def set_targets(self, area, targets, hot):
        if self.geometry() != area:
            self.setGeometry(area)
        if targets != self.targets or hot != self.hot:
            self.targets = targets
            self.hot = hot
            self.update()

    def paintEvent(self, _e):
        p = new_painter(self)
        origin = self.geometry().topLeft()
        for dock, (r, shape) in self.targets.items():
            rect = QRectF(r.translated(-origin))
            radius = FACE_RADIUS[shape]
            hot = dock == self.hot
            p.setBrush(alpha(ACTION_BLUE, 0.22) if hot else QColor(28, 28, 30, 90))
            p.setPen(make_pen(ACTION_BLUE, 2.0) if hot else make_pen(QColor(255, 255, 255, 120), 1.2, style=Qt.DashLine))
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)
            tall = rect.height() > 60
            cx = rect.center().x()
            cy = rect.center().y() - (8 if tall else 0)
            draw_centered_text(p, cx, cy, SHAPE_LABEL[shape], ui_font(15 if hot else 13, True),
                               TEXT if hot else TEXT_SUB)
            if tall:
                draw_centered_text(p, cx, cy + 20, DOCK_LABEL[dock], ui_font(12), TEXT_SUB)


class DockController:
    """小窓の置き場所の計算と、掴んで動かしている間の候補の枠。

    宿主（小窓）に求めるもの：
      win          … 置く窓（QWidget。frameGeometry / setGeometry / move / raise_ を使う）
      face_active  … () -> bool：いま面（パネル／細長いバー／四角）を出しているか（画面のふちなら False）
    置いた画面は覚えておく（掴んで離した画面。画面のふち・形が変わる動き・元の大きさに戻すときも同じ画面を使う）"""

    def __init__(self, win, face_active):
        self.win = win
        self._face_active = face_active
        self._screen = None
        self.ghosts = DockGhosts()
        self.ghost_dock = None   # 掴んで動かしている間に指している置き場所
        self._ghost_screen = None

    # ---- 置いた画面 ----
    def screen(self):
        """置いた画面（覚えていない・外されたときは窓の中心がある画面）"""
        if self._screen is not None and self._screen in QGuiApplication.screens():
            return self._screen
        return screen_at(self.win.frameGeometry().center())

    def set_screen(self, screen):
        """置いた画面を覚える。変わったら True"""
        if screen is None or screen is self._screen:
            return False
        self._screen = screen
        return True

    # ---- 置き場所ごとの位置 ----
    def targets(self, screen=None, size=None):
        """置き場所ごとの左上座標 {dock: (x, y)}。作業領域（タスクバーを除く）の内側、余白 DOCK_MARGIN。
        size=(幅, 高さ) を渡すと、その大きさになったときの位置を返す"""
        win = self.win.frameGeometry()
        screen = screen or self.screen()
        # ウィンドウの内側に影の余白があるので、見えている面が端から DOCK_MARGIN になるよう寄せる
        m = DOCK_MARGIN - (FACE_PAD if self._face_active() else 0)
        ww, wh = size if size else (win.width(), win.height())
        return dock_positions(_rect_tuple(screen.availableGeometry()), ww, wh, m)

    def face_rects(self, screen=None):
        """置き場所ごとに、そこへ置いたときの面（影を除く）の位置と形 {dock: (QRect 画面の座標, 形)}"""
        out = {}
        for dock in DOCKS:
            shape = DOCK_SHAPE[dock]
            x, y = self.targets(screen=screen, size=face_box(shape))[dock]
            bw, bh = FACE_SIZE[shape]
            out[dock] = (QRect(x + FACE_PAD, y + FACE_PAD, bw, bh), shape)
        return out

    def nearest(self, gpos, current, screen=None):
        """マウスの位置にいちばん近い置き場所（候補の面の上にあればそれ。決まらなければ current）"""
        best, best_d = current, None
        for dock, (r, _shape) in self.face_rects(screen).items():
            if r.contains(gpos):
                return dock
            c = r.center()
            d = (c.x() - gpos.x()) ** 2 + (c.y() - gpos.y()) ** 2
            if best_d is None or d < best_d:
                best, best_d = dock, d
        return best

    def face_global_rect(self, shape):
        """見えている面（影を除く）の画面の座標"""
        bw, bh = FACE_SIZE[shape]
        g = self.win.frameGeometry()
        return QRect(g.x() + FACE_PAD, g.y() + FACE_PAD, bw, bh)

    @staticmethod
    def anchor(dock):
        return DOCK_ANCHOR.get(dock, ("r", "t"))

    # ---- 掴んで動かしている間の行き先の候補 ----
    def show_ghosts(self, gpos, current):
        screen = QGuiApplication.screenAt(gpos) or self.screen()
        self.ghost_dock = self.nearest(gpos, current, screen)
        self._ghost_screen = screen
        first = not self.ghosts.isVisible()
        self.ghosts.set_targets(screen.availableGeometry(), self.face_rects(screen), self.ghost_dock)
        if first:
            self.ghosts.show()
            self.win.raise_()   # 掴んでいる小窓は候補の枠より前に

    def hide_ghosts(self):
        """候補の枠を消して、(指していた置き場所, その画面) を返す"""
        target = (self.ghost_dock, self._ghost_screen)
        self.ghost_dock = None
        self._ghost_screen = None
        self.ghosts.hide()
        return target

    def close(self):
        self.ghosts.close()

    # ---- 置く ----
    def set_geom(self, x, y, w, h):
        """位置と大きさを1回で変える（大きさを先に変えて一瞬ずれた場所に出ないように）"""
        win = self.win
        win.setMinimumSize(1, 1)
        win.setMaximumSize(16777215, 16777215)
        win.setGeometry(x, y, w, h)
        win.setMinimumSize(w, h)
        win.setMaximumSize(w, h)

    def ensure_on_screen(self):
        """ウィンドウが1つのモニターに完全に収まるように位置を補正する。
        デュアルモニターの「間」に落ちたり、2画面をまたいで置かれたりすると表示が壊れる・見えなくなるため、
        いちばん近いモニターの中へ押し戻す"""
        win = self.win.frameGeometry()
        avail = screen_at(win.center()).availableGeometry()
        if avail.contains(win):
            return  # 1画面に完全に収まっている → そのまま
        self.win.move(*clamp_into(_rect_tuple(win), _rect_tuple(avail)))
