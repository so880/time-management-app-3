# -*- coding: utf-8 -*-
"""形・置き場所の大きさと位置の計算（Qt を使わない。テストから直接呼べる）。
長方形は (左, 上, 幅, 高さ) のタプルで扱う（Qt の QRect と同じ意味。右端・下端は 左+幅−1・上+高さ−1）"""

# ===== 形（パネル／細長いバー／四角）。2026-11-07：前の カード／まる／カップ・テーマは廃止 =====
#   sheet = パネル（再生中の表示のような横長の板）／ strip = 細長いバー（1行）／ tile = 四角（デスクトップのウィジェット風）
SHAPE_DEFAULT = "sheet"
SHAPE_LABEL = {"sheet": "パネル", "strip": "細長いバー", "tile": "四角"}
FACE_SIZE = {"sheet": (300, 128), "strip": (344, 48), "tile": (168, 168)}   # 見えている面の大きさ
FACE_RADIUS = {"sheet": 20.0, "strip": 24.0, "tile": 24.0}
FACE_PAD = 12          # 面のまわりの影の余白（ウィンドウは面よりこれだけ大きい。影の外は透明でクリックは下へ）

# ===== 置き場所：右上 tr／左上 tl／上の中央 tc／下の中央 bc／右の中央 rm =====
# 形は置き場所だけで決まる（2026-11-07 依頼者：ボタンで形を変えるのは分かりにくい）。
# 掴んで動かしている間は、行き先の候補を形つきの薄い枠で出し、指している候補を強調する。離すとそこへ吸い付いて形が変わる。
#   角（右上・左上）＝パネル：横長で角に収まり、画面の中央を空けておける
#   上・下の中央＝細長いバー：高さが低く、ウィンドウのタイトル・タスクバーの近くでも内容を隠しにくい
#   右の中央＝四角：画面の右端の中ほどは、最大化したウィンドウでもスクロールバーの横の余白になりやすく、
#     上下の端（タイトル・タブ・タスクバー）に重ならない。右上と同じ右側なので、手の動きも近い
DOCK_SHAPE = {"tr": "sheet", "tl": "sheet", "tc": "strip", "bc": "strip", "rm": "tile"}
DOCK_LABEL = {"tr": "右上", "tl": "左上", "tc": "上の中央", "bc": "下の中央", "rm": "右の中央"}
DOCK_ANCHOR = {"tr": ("r", "t"), "tl": ("l", "t"), "tc": ("c", "t"), "bc": ("c", "b"), "rm": ("r", "m")}
DOCK_MARGIN = 12


def face_box(shape):
    """形の窓の大きさ（面＋まわりの影の余白）"""
    bw, bh = FACE_SIZE[shape]
    return bw + FACE_PAD * 2, bh + FACE_PAD * 2


def dock_positions(avail, ww, wh, margin):
    """置き場所ごとの窓の左上座標 {dock: (x, y)}。avail は作業領域（タスクバーを除く）の (左, 上, 幅, 高さ)、
    窓の大きさ ww×wh"""
    left, top, width, height = avail
    right, bottom = left + width - 1, top + height - 1
    m = margin
    return {
        "tr": (right - ww - m + 1, top + m),
        "tl": (left + m, top + m),
        "tc": (left + (width - ww) // 2, top + m),
        "bc": (left + (width - ww) // 2, bottom - wh - m + 1),
        "rm": (right - ww - m + 1, top + (height - wh) // 2),
    }


def anchored_pos(w, h, cw, ch, anchor):
    """置き場所の端（右上なら右と上）に寄せた、大きさ cw×ch の面の左上（窓 w×h の中の座標）"""
    ax, ay = anchor
    x = FACE_PAD if ax == "l" else (w - FACE_PAD - cw if ax == "r" else (w - cw) / 2)
    y = FACE_PAD if ay == "t" else (h - FACE_PAD - ch if ay == "b" else (h - ch) / 2)
    return x, y


def nearest_rect(point, rects):
    """点を含む長方形の番号。どれにも入っていなければ中心がいちばん近いもの（rects が空なら None）。
    複数のモニターから1つ選ぶとき（隙間に落ちた窓・マウスの位置）に使う"""
    px, py = point
    best, best_d = None, None
    for i, (x, y, w, h) in enumerate(rects):
        if x <= px < x + w and y <= py < y + h:
            return i
        cx, cy = x + w // 2, y + h // 2
        d = (cx - px) ** 2 + (cy - py) ** 2
        if best_d is None or d < best_d:
            best, best_d = i, d
    return best


def clamp_into(rect, area):
    """長方形 rect をできるだけ動かさずに area の中へ入れた左上 (x, y)"""
    x, y, w, h = rect
    ax, ay, aw, ah = area
    return min(max(x, ax), ax + aw - w), min(max(y, ay), ay + ah - h)
