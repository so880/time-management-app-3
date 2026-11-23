# -*- coding: utf-8 -*-
"""色・書体・描く道具（面・ボタン・板で共通に使う）"""
import math

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import QWidget

# ===== 色（Apple のダークのシステムカラー。緑は「記録中」、青は操作の意味だけに使う） =====
TEXT = QColor(255, 255, 255)                  # 文字
TEXT_SUB = QColor(235, 235, 245, 153)         # 文字（補足）＝ rgba(235,235,245,.6)
SEPARATOR = QColor(84, 84, 88, 166)           # 区切り線
TRACK = QColor(255, 255, 255, 40)             # 進み具合の下地
ACCENT = QColor("#30D158")                    # 記録中（緑）
WARN = QColor("#FF9F0A")                      # 注意（オレンジ）：計測中だが、カメラで席にいた分として数えられていない
HIT_FILL = QColor(0, 0, 0, 1)                 # 見えない掴みしろ（完全な透明だとクリックが下に抜ける）
FACE_SURF = QColor(28, 28, 30, 242)           # 面（#1C1C1E をほんの少し透かす）
FACE_HAIR = QColor(255, 255, 255, 30)         # 縁のごく細い線
FACE_FILL = QColor(118, 118, 128, 61)         # カプセル・押せる部分の塗り（Apple の tertiary fill）
FACE_FILL_HOVER = QColor(118, 118, 128, 100)
FACE_FILL_DIM = QColor(118, 118, 128, 40)
PICK_SURF = QColor(44, 44, 46, 250)           # タスクを選ぶ板の面（#2C2C2E。浮いている部品）
ACTION_BLUE = QColor("#0A84FF")               # 操作の色（ボタンの塗り・選んだ印・行き先の候補・「元の大きさ」）
LINK_BLUE = QColor(100, 170, 255)             # 青の文字だけのボタン（「終了して記録」「記録しない」）
STOP_GRAY = QColor(72, 72, 74)                # 記録中のスタート／ストップのボタン（止める操作は目立たせすぎない）
EDGE_SURF = QColor(0, 0, 0)                   # 画面のふちの面（下の文字が透けないよう不透明）
EDGE_HAIR = QColor(255, 255, 255, 56)         # ふちの縁の線（暗いウィンドウの上でも輪郭が分かる明るさ）

# メニュー・吹き出しの見た目（部品は自分で描くので、ここは Qt の標準部品の分だけ）
WIDGET_QSS = """
QFrame#card { background: transparent; border: none; }
QMenu {
    background-color: #2c2c2e; color: #ffffff;
    border: 1px solid rgba(255, 255, 255, 30); padding: 4px;
}
QMenu::item { padding: 6px 24px 6px 24px; border-radius: 6px; }
QMenu::item:selected { background-color: rgba(10, 132, 255, 200); color: white; }
QMenu::item:disabled { color: rgba(235, 235, 245, 153); }
QMenu::separator { height: 1px; background: rgba(84, 84, 88, 166); margin: 4px 8px; }
QToolTip { background-color: #2c2c2e; color: #ffffff; border: 1px solid rgba(255, 255, 255, 30); }
QLineEdit#pickSearch {
    background: transparent; color: #ffffff; border: none;
    selection-background-color: rgba(10, 132, 255, 200);
}
"""

# ===== 書体（OS の標準の書体） =====
UI_FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "Yu Gothic UI", "Meiryo"]
_FONTS = {}


def ui_font(px, bold=False):
    """OS 標準の書体・等幅数字（tnum）。大きさは論理ピクセル"""
    key = (px, bold)
    f = _FONTS.get(key)
    if f is None:
        f = QFont()
        f.setFamilies(UI_FAMILIES)
        f.setPixelSize(px)
        f.setWeight(QFont.DemiBold if bold else QFont.Normal)
        try:
            tag = QFont.Tag.fromString("tnum")
            if tag is not None:
                f.setFeature(tag, 1)
        except AttributeError:
            pass   # QFont.Tag が無い古い Qt（6.7 より前）：Segoe UI の数字は元から等幅なので何もしなくてよい
        _FONTS[key] = f
    return f


def text_width(font, text):
    return QFontMetricsF(font).horizontalAdvance(text)


# ===== 色・数の計算 =====
def alpha(c, a):
    """色 c の濃さを a 倍にする（0〜1 に収める）"""
    c = QColor(c)
    c.setAlphaF(c.alphaF() * max(0.0, min(1.0, a)))
    return c


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c0, c1, t):
    """2つの色の間（t=0 で c0、1 で c1）"""
    return QColor(int(lerp(c0.red(), c1.red(), t)), int(lerp(c0.green(), c1.green(), t)),
                  int(lerp(c0.blue(), c1.blue(), t)), int(lerp(c0.alpha(), c1.alpha(), t)))


def fade_pair(run):
    """止まっている側・記録中側の文字の濃さ。前半で片方を消し、後半でもう片方を出す"""
    return max(0.0, 1.0 - 2.0 * run), max(0.0, 2.0 * run - 1.0)


# ===== 動き =====
def make_anim(parent, on_value, duration=None, curve=None, start=None, end=None, on_done=None):
    """0〜1 などの値を時間で変える動き（QVariantAnimation）。値が変わるたびに on_value(値)、終わったら on_done()"""
    a = QVariantAnimation(parent)
    if duration is not None:
        a.setDuration(duration)
    if curve is not None:
        a.setEasingCurve(curve)
    if start is not None:
        a.setStartValue(start)
    if end is not None:
        a.setEndValue(end)
    a.valueChanged.connect(on_value)
    if on_done is not None:
        a.finished.connect(on_done)
    return a


def restart_anim(anim, start, end, duration, curve=None):
    """動きを止めて、start → end を duration ミリ秒で始め直す"""
    anim.stop()
    if curve is not None:
        anim.setEasingCurve(curve)
    anim.setStartValue(float(start))
    anim.setEndValue(float(end))
    anim.setDuration(max(1, int(duration)))
    anim.start()


# ===== 描く道具 =====
def new_painter(widget):
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    return p


def hairline(widget):
    """画面の1ピクセルの太さ（論理ピクセル）"""
    return 1.0 / max(1.0, widget.devicePixelRatioF())


def make_pen(color, width, cap=None, join=None, style=None):
    pen = QPen(color)
    pen.setWidthF(width)
    if cap is not None:
        pen.setCapStyle(cap)
    if join is not None:
        pen.setJoinStyle(join)
    if style is not None:
        pen.setStyle(style)
    return pen


def draw_text(p, x, cy, text, font, color, max_w=None, right=False):
    """縦中央 cy に1行。max_w を超えるときは末尾を … にする。描いた幅を返す"""
    fm = QFontMetricsF(font)
    if max_w is not None:
        if max_w < fm.horizontalAdvance("…") + 2:
            return 0.0
        text = fm.elidedText(text, Qt.ElideRight, max_w)
    tw = fm.horizontalAdvance(text)
    if right:
        x -= tw
    p.setFont(font)
    p.setPen(color)
    # ascent/descent から縦中央を出す（数字と日本語が同じ高さに並ぶ）
    p.drawText(QPointF(x, cy + (fm.ascent() - fm.descent()) / 2), text)
    return tw


def draw_centered_text(p, cx, cy, text, font, color):
    """中心 (cx, cy) に1行"""
    return draw_text(p, cx - text_width(font, text) / 2, cy, text, font, color)


def paint_soft_shadow(p, rect, radius, steps, strength, spread, lift, drop):
    """やわらかい影：下に少しずらした角丸を何枚か薄く重ねる（影の外は透明でクリックは下に抜ける）。
    steps 枚・いちばん濃い所の濃さ strength・横の広がり spread・上の広がり lift・下へのずれ drop"""
    p.setPen(Qt.NoPen)
    for i in range(1, steps):
        a = strength * (1 - i / float(steps)) ** 2
        p.setBrush(QColor(0, 0, 0, int(a)))
        r = rect.adjusted(-i * spread, -i * lift + drop, i * spread, i * 0.9 + drop)
        p.drawRoundedRect(r, radius + i * spread, radius + i * spread)


def paint_surface(p, widget, rect, radius, fill, hair_color):
    """面（角丸の塗り）＋ごく細い縁"""
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    p.drawRoundedRect(rect, radius, radius)
    hair = hairline(widget)
    p.setPen(make_pen(hair_color, hair))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(rect.adjusted(hair / 2, hair / 2, -hair / 2, -hair / 2), radius, radius)


def paint_bar(p, x0, x1, y, th, frac, a, track=True):
    """進み具合の線（下地＋緑）。frac は 0〜1"""
    r = th / 2
    p.setPen(Qt.NoPen)
    if track:
        p.setBrush(alpha(TRACK, a))
        p.drawRoundedRect(QRectF(x0, y - r, x1 - x0, th), r, r)
    fw = (x1 - x0) * max(0.0, min(1.0, frac))
    if fw > 0.5:
        p.setBrush(alpha(ACCENT, a))
        p.drawRoundedRect(QRectF(x0, y - r, max(th, fw), th), r, r)


def grab_clear(wd):
    """部品を透明な下地の絵にする（grab は下地を窓の色で塗るため、自分で描かせる）"""
    dpr = max(1.0, wd.devicePixelRatioF())
    pix = QPixmap(max(1, int(math.ceil(wd.width() * dpr))), max(1, int(math.ceil(wd.height() * dpr))))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.transparent)
    wd.render(pix, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
    return pix
