# -*- coding: utf-8 -*-
"""形（パネル／細長いバー／四角）・置き場所・画面のふちの大きさと、面の中の配置"""
from PySide6.QtCore import QRectF

# 形・置き場所の大きさと位置（Qt を使わない部分）は geometry.py。ここでは Qt の型で使う部分と動きの長さ
from .geometry import FACE_SIZE, anchored_pos

FACE_RUN_MS = 300      # 止まっている ⇄ 記録中 の切り替わり（時間が大きくなる・▶ が ■ に変わる）
FACE_IN_MS = 260       # ミニ表示から戻ったときに中身がふわっと出る長さ
MORPH_MS = 460         # 形が変わる動き（大きさはばねのように少し行きすぎて戻る。中身は入れ替わりに薄く消えて出る）
MORPH_OVERSHOOT = 0.9
MORPH_SLACK = 8        # 形が変わる間だけ、行きすぎの分だけ窓を大きくしておく
STRIP_STATUS_SEC = 6   # 細いバーで「記録しました」などをカプセルの場所に出しておく秒数

# ===== 画面のふち（ミニ表示）：置いた画面の上端の中央に、余白なしで張り付く（2026-11-07） =====
# 最大化したウィンドウの上端は、左（タブ・メニュー）と右（最小化・最大化・閉じる）に部品があり、
# 中央はタイトルの文字か空いていることが多い。下中央はタスクバーのアイコン・状態バー、右端はスクロールバーと重なる。
# 普段は上端から垂れた小さな「ふち」だけ。乗せると下へ伸びて板（300×88）になる。
# 2026-11-07 依頼者の声：「カーソルを置く場所がかなりシビア」「どこにあるか分かりにくい」→
#   ・普段の形を少し大きく（時間つき 112×20／線だけ 180×9）、縁の線を少し明るく
#   ・乗せる場所は見えている形より広い帯（EDGE_BAND：上端中央の 260×28）。帯はマウスの位置を
#     見て判定するだけなので、帯の中でもふちの外のクリックはそのまま下のアプリに届く
EDGE_LIPS = {"edge": (112.0, 20.0),       # 時間つき：黒い小さな板に「● 25:36」と、下に1時間で端まで伸びる線
             "edge_thin": (180.0, 9.0)}   # 線だけ：太めの線（進み具合の緑がはっきり見える）
EDGE_PANEL = (300.0, 88.0)     # 開いたときの板
EDGE_EAR = 8.0                 # 上端とつながる内側の丸み（開いたとき）
EDGE_REST_PAD = (16, 4)        # 普段のウィンドウ＝形＋左右 8・下 4 の掴みしろ（これより外のクリックは邪魔しない）
EDGE_PEEK_PAD = (48, 8)        # 「ここにいます」の合図で少しふくらむ間だけ、形にこれを足した大きさ
EDGE_OPEN_BOX = (336, 96)      # 開く・閉じる間と開いている間（行きすぎの分の余白つき。形の外は透明でクリックが下に抜ける）
EDGE_BAND = (260, 28)          # マウスがこの帯（上端の中央）に止まると開く
EDGE_LIP_TIME_FONT = 12        # 時間つきのふちの数字の大きさ
EDGE_CONTENT_MS = 300          # 中身が出そろうまで（3行を 60ms ずつずらす）
EDGE_ROW_STAGGER_MS = 60
EDGE_ROW_FADE_MS = 160


def face_layout(shape, run, pill_need, time_w, tired_w=0.0):
    """形の中の配置（面の左上からの座標）。
    run（0=止まっている〜1=記録中）で、細いバーは時間の欄が開いてカプセルが右へ寄る。
    tired_w（「疲れた」のカプセルの幅）：記録中はカプセルの右に置き、そのぶんタスクのカプセルを縮める（2026-12-03）"""
    bw, bh = FACE_SIZE[shape]
    L = {"W": float(bw), "H": float(bh), "slot": 0.0}
    run_c = max(0.0, min(1.0, run))
    if shape == "sheet":
        # 「疲れた」は丸いボタン（上端 42）のすぐ上なので、少し低く（22。タスクのカプセルと
        # 縦の中央をそろえる）して間をあける
        tw = tired_w * 22 / 28
        room = (tw + 8) * run_c if tired_w else 0.0
        L["pill"] = QRectF(16, 14, max(96.0, min(pill_need, bw - 16 - 16 - room)), 28)
        L["tired"] = QRectF(bw - 16 - tw, 17, tw, 22)
        L["btn"] = QRectF(bw - 16 - 44, 42, 44, 44)
        L["time"] = (16.0, 64.0, 28.0, 34.0)      # 左, 縦の中央, 止まっている間の大きさ, 記録中の大きさ
        L["bar"] = (16.0, bw - 16.0, 95.0)
        L["foot"] = 112.0
    elif shape == "strip":
        L["btn"] = QRectF(8, 8, 32, 32)
        L["time"] = (50.0, 24.0, 17.0, 17.0)
        L["slot"] = (time_w + 12) * max(0.0, min(1.0, run))
        x = 48 + L["slot"]
        room = (tired_w + 6) * run_c if tired_w else 0.0
        L["pill"] = QRectF(x, 10, max(40.0, bw - 10 - x - room), 28)
        L["tired"] = QRectF(bw - 10 - tired_w, 10, tired_w, 28)
        L["bar"] = (24.0, bw - 24.0, bh - 3.0)
    else:   # tile
        tw = tired_w * 26 / 28
        room = (tw + 6) * run_c if tired_w else 0.0
        L["pill"] = QRectF(12, 12, max(72.0 - room, min(pill_need * 26 / 28, bw - 12 - 12 - room)), 26)
        L["tired"] = QRectF(bw - 12 - tw, 12, tw, 26)
        L["time"] = (14.0, 70.0, 26.0, 30.0)
        L["cap"] = 96.0
        L["ring"] = QRectF(bw - 14 - 52, bh - 14 - 52, 52, 52)
        L["btn"] = L["ring"].adjusted(6, 6, -6, -6)
    return L


def anchored_rect(w, h, cw, ch, anchor):
    """置き場所の端（右上なら右と上）に寄せた、大きさ cw×ch の面の位置（窓 w×h の中の座標）"""
    x, y = anchored_pos(w, h, cw, ch, anchor)
    return QRectF(x, y, cw, ch)
