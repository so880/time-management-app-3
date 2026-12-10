# -*- coding: utf-8 -*-
"""面（パネル／細長いバー／四角・画面のふち・形の変わる途中）を QPainter で描く部品"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath
from PySide6.QtWidgets import QFrame

from .clock import fmt_clock
from .geometry import FACE_PAD, FACE_RADIUS, FACE_SIZE, SHAPE_DEFAULT
from .shapes import (
    EDGE_CONTENT_MS, EDGE_EAR, EDGE_LIP_TIME_FONT, EDGE_LIPS, EDGE_OPEN_BOX, EDGE_PANEL, EDGE_ROW_FADE_MS,
    EDGE_ROW_STAGGER_MS, anchored_rect,
)
from .state import MINI_STYLE_DEFAULT
from .style import (
    ACTION_BLUE, EDGE_HAIR, EDGE_SURF, FACE_HAIR, FACE_SURF, LINK_BLUE, ACCENT, HIT_FILL, TEXT_SUB, WARN,
    TEXT, TRACK, alpha, draw_centered_text, draw_text, fade_pair, hairline, lerp, make_pen, mix,
    new_painter, paint_bar, paint_soft_shadow, paint_surface, ui_font, text_width,
)


class FaceCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._shape = SHAPE_DEFAULT
        self._mini = False
        self._mini_style = MINI_STYLE_DEFAULT
        self._running = False
        # 画面のふち用：経過秒・タスク名・開いた割合・中身の出方・合図のふくらみ・指している操作・始めた時刻
        self._edge = {"elapsed": 0, "task": "", "hover": 0.0, "content": 0.0, "peek": 0.0, "hot": None,
                      "since": ""}
        # 計測中の数える分（画面のふち用）：短い文「数えた 18分」・注意（数えていないとき）。QuickWidget._push_counting が渡す
        self._counting = {"short": "", "warn": ""}
        self._face = None    # 面の表示内容（QuickWidget._layout_face が渡す）
        self._morph = None   # 形が変わる途中（QuickWidget._morph_to が渡す）

    def set_face(self, info):
        self._face = info
        self.update()

    def set_look(self, shape, mini, mini_style, running):
        self._shape = shape
        self._mini = mini
        self._mini_style = mini_style
        self._running = bool(running)
        self.update()

    def set_running(self, running):
        self._running = bool(running)
        self.update()

    def set_edge_info(self, elapsed, task, hover, content, peek, hot, since):
        """画面のふちの表示内容（EdgeController.push_info が渡す）"""
        self._edge = {
            "elapsed": max(0, int(elapsed)),
            "task": task or "",
            # 画面のふちは行きすぎて戻る動き（OutBack）なので、0〜1 を少し超える値もそのまま使う
            "hover": max(-0.2, min(1.2, float(hover))),
            "content": max(0.0, min(1.0, float(content))),
            "peek": max(0.0, min(1.0, float(peek))),
            "hot": hot,
            "since": since or "",
        }
        self.update()

    def set_counting(self, short, warn):
        """画面のふちに出す「数えた 18分」と、数えていないときの注意（2026-12-01）"""
        new = {"short": short or "", "warn": warn or ""}
        if new != self._counting:
            self._counting = new
            self.update()

    def set_morph(self, morph):
        self._morph = morph
        self.update()

    def paintEvent(self, _event):
        p = new_painter(self)
        w, h = float(self.width()), float(self.height())
        if self._mini:
            self._paint_edge(p, w, h)
        elif self._morph:
            self._paint_morph(p, w, h)
        elif self._face:
            self._paint_face(p)

    # =========================================================
    # 画面のふち：上端から垂れた細いふち。乗せると下へ伸びて板になり、中身が上から順に出る
    # =========================================================
    def edge_layout(self, w=None):
        """開いたときの板の中の配置（動きの途中でも中身は動かさず、形で切り抜く）。
        ボタンの当たり判定にも使う。返す座標はこの部品の中の座標"""
        w = float(self.width() if w is None else w)
        pw, _ph = EDGE_PANEL
        left = (w - pw) / 2
        right = left + pw
        stop_w = text_width(ui_font(13, True), "終了して記録") + 28
        link_w = text_width(ui_font(12), "元の大きさ") + 16
        return {
            "left": left, "right": right,
            "row1": 22.0, "row2": 53.0, "bar": 78.0,
            "stop": QRectF(right - 16 - stop_w, 53.0 - 14, stop_w, 28),
            "restore": QRectF(right - 8 - link_w, 22.0 - 11, link_w, 22),
        }

    def edge_button_at(self, pos):
        """開ききって中身が出ているときだけ、押した位置の操作（'stop' / 'restore'）を返す"""
        if self._edge["hover"] < 0.8 or self._edge["content"] < 0.6:
            return None
        lay = self.edge_layout()
        for key in ("stop", "restore"):
            if lay[key].adjusted(-2, -2, 2, 2).contains(QPointF(pos)):
                return key
        return None

    @staticmethod
    def _edge_path(x0, x1, ph, rb, ear, closed=True):
        """上端（y=0）にぴったり付いた形。上の角は外へ広がる内側の丸み（ear）、下の角は丸み rb"""
        path = QPainterPath()
        path.moveTo(x0 - ear, 0)
        path.quadTo(x0, 0, x0, ear)
        path.lineTo(x0, ph - rb)
        path.quadTo(x0, ph, x0 + rb, ph)
        path.lineTo(x1 - rb, ph)
        path.quadTo(x1, ph, x1, ph - rb)
        path.lineTo(x1, ear)
        path.quadTo(x1, 0, x1 + ear, 0)
        if closed:
            path.closeSubpath()
        return path

    def edge_lip_size(self, style=None):
        """普段見えている形の大きさ。時間つきは数字（1時間を超えると桁が増える）が収まる幅にする"""
        style = style or self._mini_style
        lw, lh = EDGE_LIPS.get(style, EDGE_LIPS["edge"])
        if style == "edge":
            tw = text_width(ui_font(EDGE_LIP_TIME_FONT, True), fmt_clock(self._edge["elapsed"]))
            short = self._lip_short()
            if short:
                tw += 8 + text_width(ui_font(11), short)
            lw = max(lw, math.ceil(14 + 6 + 6 + tw + 14))
        return float(lw), float(lh)

    def _lip_short(self):
        """普段のふちの数字の横に出す「数えた 18分」（記録中だけ）"""
        return self._counting["short"] if self._running else ""

    def _dot_color(self):
        """記録中で数えていないときはオレンジ、記録中は緑、止まっている間は灰色"""
        return WARN if (self._running and self._counting["warn"]) else self._state_color()

    def _state_color(self):
        """記録中は緑、止まっている間は灰色"""
        return ACCENT if self._running else TEXT_SUB

    def _paint_edge(self, p, w, h):
        e = self._edge
        t = e["hover"]                       # 形の開き（行きすぎで 1 を少し超える／戻りで 0 を少し下回る）
        tc = max(0.0, min(1.0, t))
        pk = math.sin(math.pi * e["peek"]) if e["peek"] > 0 else 0.0   # 合図：0→1→0
        hair = hairline(self)
        timed = self._mini_style == "edge"   # 時間つき（既定）／線だけ
        lw, lh = self.edge_lip_size()
        pw_full, ph_full = EDGE_PANEL
        pw = max(lw * 0.9, lerp(lw, pw_full, t) + 22.0 * pk)
        ph = max(4.0, lerp(lh, ph_full, t) + 3.0 * pk)
        cx = w / 2
        x0, x1 = cx - pw / 2, cx + pw / 2
        rb = min(ph / 2, lerp(lh / 2, 16.0, tc))   # 普段は下の角を高さの半分まで丸める（カプセルの下半分）
        ear = min(ph * 0.5, lerp(3.0, EDGE_EAR, tc))

        # 普段（小さいウィンドウ）は全体に見えない掴みしろ。開いている間は形の外を完全な透明にして下へクリックを通す
        if (int(w), int(h)) != EDGE_OPEN_BOX:
            p.fillRect(QRectF(0, 0, w, h), HIT_FILL)

        shape = self._edge_path(x0, x1, ph, rb, ear)
        p.setPen(Qt.NoPen)
        p.setBrush(EDGE_SURF)
        p.drawPath(shape)
        # ごく細い縁（上端＝画面のふちには引かない）。暗いウィンドウの上でも輪郭が分かるよう少し明るめ
        p.setPen(make_pen(EDGE_HAIR, hair))
        p.setBrush(Qt.NoBrush)
        hh = hair / 2
        p.drawPath(self._edge_path(x0 + hh, x1 - hh, ph - hh, max(0.0, rb - hh), ear, closed=False))

        # 進み具合の線：普段はふちの下寄り（線だけは真ん中）→ 開くと板の下へ移る（1時間で端まで。記録中だけ緑）
        # 板の下端からの距離で決めるので、伸びている途中でも形の外にはみ出さない
        lay = self.edge_layout(w)
        rest_off = 4.0 if timed else lh / 2
        inset = lerp(rb + 4.0 if timed else 8.0, 16.0, tc)
        by = ph - lerp(rest_off, ph_full - lay["bar"], tc)
        th = lerp(2.0 if timed else 3.0, 3.0, tc) + 0.6 * pk
        bx0, bx1 = x0 + inset, x1 - inset   # 開ききると板の左右 16 の内側（形の外には出ない）
        frac = (e["elapsed"] % 3600) / 3600.0
        p.setPen(Qt.NoPen)
        p.setBrush(alpha(TRACK, 0.9 + 0.6 * pk))
        p.drawRoundedRect(QRectF(bx0, by - th / 2, bx1 - bx0, th), th / 2, th / 2)
        fw = (bx1 - bx0) * frac
        if fw > 0.5:
            p.setBrush(self._dot_color())
            p.drawRoundedRect(QRectF(bx0, by - th / 2, max(th, fw), th), th / 2, th / 2)

        # 時間つき：普段のふちに「● 25:36」。開き始めたらすぐ消す（板の大きな数字に引き継ぐ）
        if timed:
            a = max(0.0, 1.0 - tc / 0.3)
            if a > 0:
                f = ui_font(EDGE_LIP_TIME_FONT, True)
                text = fmt_clock(e["elapsed"])
                short = self._lip_short()
                fs = ui_font(11)
                extra = 8 + text_width(fs, short) if short else 0
                gx = cx - (6 + 6 + text_width(f, text) + extra) / 2
                ty = (ph - 6.0) / 2 + 1.0    # 下の線の上の残りの中央
                p.setPen(Qt.NoPen)
                p.setBrush(alpha(self._dot_color(), a))
                p.drawEllipse(QRectF(gx, ty - 3, 6, 6))
                tw = draw_text(p, gx + 12, ty, text, f, alpha(TEXT, a))
                if short:   # 「数えた 18分」（数えていないときはオレンジ）
                    draw_text(p, gx + 12 + tw + 8, ty, short, fs,
                              alpha(WARN if self._counting["warn"] else TEXT_SUB, a))

        if e["content"] <= 0.0 or tc <= 0.55:
            return
        p.save()
        p.setClipPath(shape)
        self._paint_edge_content(p, lay, tc)
        p.restore()

    def _paint_edge_content(self, p, lay, tc):
        """開いた板の中身（3つ）を上から順に少しずつずらして出す"""
        e = self._edge
        c = e["content"]
        gate = max(0.0, min(1.0, (tc - 0.55) / 0.35))   # 形が十分に開くまで中身を出さない（戻るときは先に消す）

        def row_alpha(i):
            x = (c * EDGE_CONTENT_MS - i * EDGE_ROW_STAGGER_MS) / EDGE_ROW_FADE_MS
            x = max(0.0, min(1.0, x))
            return gate * (1 - (1 - x) ** 3)   # OutCubic

        left = lay["left"]
        # 1行目：記録中の点＋タスク名 ／ 右に「元の大きさ」
        a = row_alpha(0)
        if a > 0:
            y = lay["row1"] + (1 - a) * 4
            p.setPen(Qt.NoPen)
            p.setBrush(alpha(self._dot_color(), a))
            p.drawEllipse(QRectF(left + 16, y - 3, 6, 6))
            r = lay["restore"]
            if e["hot"] == "restore":
                p.setBrush(alpha(QColor(255, 255, 255, 26), a))
                p.drawRoundedRect(r.translated(0, (1 - a) * 4), 11, 11)
            draw_text(p, r.left() + 8, y, "元の大きさ", ui_font(12), alpha(ACTION_BLUE, a))
            warn = self._counting["warn"] if self._running else ""
            if warn:   # 数えていないとき：タスク名の代わりに理由（例「席にいない・12分前から数えていません」）
                draw_text(p, left + 28, y, warn, ui_font(12, True), alpha(WARN, a), max_w=r.left() - (left + 28) - 8)
            else:
                draw_text(p, left + 28, y, e["task"] or "あとで決める", ui_font(13, True), alpha(TEXT, a),
                          max_w=r.left() - (left + 28) - 8)
        # 2行目：大きな経過時間＋始めた時刻
        a = row_alpha(1)
        if a > 0:
            y = lay["row2"] + (1 - a) * 4
            sr = lay["stop"]
            tw = draw_text(p, left + 15, y, fmt_clock(e["elapsed"]), ui_font(28, True), alpha(TEXT, a))
            since = self._lip_short() or (f"{e['since']} から" if e["since"] else "")   # 「数えた 18分」を優先
            f_since = ui_font(12)
            if since and left + 15 + tw + 8 + text_width(f_since, since) <= sr.left() - 8:
                # 入りきらないとき（1時間を超えた等）は途中で切らずに出さない
                counted_warn = bool(self._lip_short()) and bool(self._counting["warn"])
                draw_text(p, left + 15 + tw + 8, y + 5, since, f_since, alpha(WARN if counted_warn else TEXT_SUB, a))
        # 3つ目：「終了して記録」（少し遅れて出る）
        a = row_alpha(2)
        if a > 0:
            sr = lay["stop"].translated(0, (1 - a) * 4)
            p.setPen(Qt.NoPen)
            p.setBrush(alpha(ACTION_BLUE, a * (0.34 if e["hot"] == "stop" else 0.22)))
            p.drawRoundedRect(sr, sr.height() / 2, sr.height() / 2)
            draw_centered_text(p, sr.center().x(), sr.center().y(), "終了して記録", ui_font(13, True),
                               alpha(LINK_BLUE, a))

    # =========================================================
    # パネル／細長いバー／四角
    # 文字・時間・進み具合はここで描き、押せる部品（タスクのカプセル・丸いボタン）は本物の部品を上に重ねる。
    # 座標は face_layout の座標で描く。
    # =========================================================
    def _paint_face_surface(self, p, rect, radius):
        """やわらかい影＋面＋細い縁"""
        paint_soft_shadow(p, rect, radius, steps=10, strength=30, spread=0.9, lift=0.6, drop=3)
        paint_surface(p, self, rect, radius, FACE_SURF, FACE_HAIR)

    def _paint_face(self, p):
        bw, bh = FACE_SIZE[self._shape]
        rect = QRectF(FACE_PAD, FACE_PAD, bw, bh)
        self._paint_face_surface(p, rect, FACE_RADIUS[self._shape])
        self._paint_content(p, self._shape, self._face, rect.topLeft(), self._face["in"])

    def _paint_content(self, p, shape, info, origin, ci):
        p.save()
        p.translate(origin.x(), origin.y() + (1 - ci) * 4)
        L = info["layout"]
        run = info["run"]
        if shape == "sheet":
            self._face_sheet(p, info, L, run, ci)
        elif shape == "strip":
            self._face_strip(p, info, L, run, ci)
        else:
            self._face_tile(p, info, L, run, ci)
        p.restore()

    def _paint_morph(self, p, w, h):
        """形が変わる途中：面の大きさ・角丸を置き場所の端から伸び縮みさせ、前の中身を消しながら新しい中身を出す"""
        m = self._morph
        t = m["t"]
        tc = max(0.0, min(1.0, t))
        (fw, fh), (nw, nh) = m["from_size"], m["to_size"]
        rect = anchored_rect(w, h, lerp(fw, nw, t), lerp(fh, nh, t), m["anchor"])
        radius = lerp(m["from_r"], m["to_r"], tc)
        self._paint_face_surface(p, rect, radius)
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.save()
        p.setClipPath(clip)
        a_old = max(0.0, 1.0 - tc / 0.45)
        if a_old > 0 and m.get("pix") is not None:
            p.setOpacity(a_old)
            p.drawPixmap(anchored_rect(w, h, fw, fh, m["anchor"]).topLeft(), m["pix"])
            p.setOpacity(1.0)
        a_new = max(0.0, min(1.0, (tc - 0.4) / 0.6))
        if a_new > 0 and self._face:
            nr = anchored_rect(w, h, nw, nh, m["anchor"])
            self._paint_content(p, m["to_shape"], self._face, nr.topLeft(), a_new)
            p.setOpacity(a_new)
            for off, pix in m.get("parts") or []:
                p.drawPixmap(nr.topLeft() + off, pix)
            p.setOpacity(1.0)
        p.restore()

    def _face_time(self, p, info, x, cy, px_idle, px_run, run, a):
        """経過時間。止まっている間は小さめの灰色、記録中は大きな白（切り替わりは拡大・縮小でなめらかに）"""
        text = fmt_clock(info["elapsed"]) if info["running"] or run > 0.001 else "0:00"
        s = lerp(px_idle / px_run, 1.0, run)
        p.save()
        p.translate(x, cy)
        p.scale(s, s)
        tw = draw_text(p, 0, 0, text, ui_font(int(px_run), True), alpha(mix(TEXT_SUB, TEXT, run), a))
        p.restore()
        return tw * s

    @staticmethod
    def _face_goal_text(info, short=False):
        goal = info["goal"]
        if goal > 0:
            if short:
                return f"目標 {goal}分"
            left = goal * 60 - info["elapsed"]
            return f"目標 {goal}分 · " + (f"あと {fmt_clock(left)}" if left > 0 else "達成")
        return f"{info['since']} から" if info["since"] else ""

    @staticmethod
    def _face_frac(info):
        goal = info["goal"]
        if goal > 0:
            return max(0.0, min(1.0, info["elapsed"] / (goal * 60.0)))
        return (info["elapsed"] % 3600) / 3600.0   # 目安がないときは 1時間で1周（ミニ表示と同じ）

    @staticmethod
    def _run_label(info):
        """計測中の短い文：「記録中」＋在席判定の段階（試運転中・本番。app.py の presence_mode_text）"""
        if info.get("run_label"):
            return info["run_label"]   # 自動のタイマー：「自動で計測中・答えるまで数えません」
        mode = info.get("mode") or ""
        return f"記録中・{mode}" if mode else "記録中"

    @staticmethod
    def _face_dot_label(p, x, cy, text, a, warn="", max_w=None):
        """緑の点＋短い文（「記録中」・在席判定の段階があれば「記録中・在席は試運転中…」）。
        在席の注意（warn）があれば、オレンジの点＋注意の文"""
        p.setPen(Qt.NoPen)
        p.setBrush(alpha(WARN if warn else ACCENT, a))
        p.drawEllipse(QRectF(x, cy - 3, 6, 6))
        return 12 + draw_text(p, x + 12, cy, warn or text, ui_font(12), alpha(WARN if warn else TEXT_SUB, a),
                              max_w=max_w)

    @staticmethod
    def _face_counted(p, info, x, cy, a, max_w):
        """経過時間の右に2行：「計測 25分」「数えた 18分」（数えていないときは2行目がオレンジ）"""
        counted = info.get("counted")
        if not counted or a <= 0 or max_w < 40:
            return
        draw_text(p, x, cy - 9, f"計測 {counted[0]}分", ui_font(12), alpha(TEXT_SUB, a), max_w=max_w)
        draw_text(p, x, cy + 9, f"数えた {counted[1]}分", ui_font(12, True),
                  alpha(WARN if info.get("warn") else TEXT, a), max_w=max_w)

    def _face_sheet(self, p, info, L, run, ci):
        bw = L["W"]
        x, cy, px0, px1 = L["time"]
        tw = self._face_time(p, info, x, cy, px0, px1, run, ci)
        if run > 0.001:
            cx0 = x + tw + 12
            self._face_counted(p, info, cx0, cy, fade_pair(run)[1] * ci, L["btn"].left() - 8 - cx0)
        # 進み具合の線（記録中だけ。習慣なら時間帯の長さまで、ほかは 1時間で端まで）
        bx0, bx1, by = L["bar"]
        if run > 0.001:
            paint_bar(p, bx0, bx1, by, 3.0, self._face_frac(info), run * ci)
        fy = L["foot"]
        f12 = ui_font(12)
        a_idle, a_run = fade_pair(run)   # 先に消してから出す（途中で文字が重ならない）
        if a_idle > 0:   # 止まっている間：状態の文（記録しました 等）か、使い方のひとこと
            a = a_idle * ci
            goal = self._face_goal_text(info, short=True) if info["goal"] > 0 else ""
            gw = text_width(f12, goal) + 12 if goal else 0
            text = info["status"] or ("スタートで記録を始めます" if info["task"]
                                      else "タスクは終わってから選んでも大丈夫")
            draw_text(p, 16, fy - 6 * run, text, f12, alpha(TEXT_SUB, a), max_w=bw - 32 - gw)
            if goal:
                draw_text(p, bw - 16, fy - 6 * run, goal, f12, alpha(TEXT_SUB, a), right=True)
        if a_run > 0:
            a = a_run * ci
            fy2 = fy + 6 * (1 - run)
            warn = info.get("warn") or ""
            goal_text = "" if warn else self._face_goal_text(info)   # 数えていないときは理由を全部の幅で出す
            gw = text_width(f12, goal_text) + 12 if goal_text else 0
            self._face_dot_label(p, 16, fy2, self._run_label(info), a, warn, max_w=bw - 32 - 12 - gw)
            if goal_text:
                draw_text(p, bw - 16, fy2, goal_text, f12, alpha(TEXT_SUB, a), right=True)

    def _face_strip(self, p, info, L, run, ci):
        x, cy, px0, px1 = L["time"]
        slot = L["slot"]
        if slot > 1:
            p.save()
            p.setClipRect(QRectF(x - 2, 0, slot, L["H"]))
            self._face_time(p, info, x, cy, px0, px1, 1.0, run * ci)
            p.restore()
        if info["strip_status"]:
            r = L["pill"]
            draw_text(p, r.left() + 4, r.center().y(), info["status"], ui_font(12), alpha(TEXT_SUB, ci),
                      max_w=r.width() - 8)
        if run > 0.001:
            bx0, bx1, by = L["bar"]
            paint_bar(p, bx0, bx1, by, 2.0, self._face_frac(info), run * ci, track=False)

    def _face_tile(self, p, info, L, run, ci):
        x, cy, px0, px1 = L["time"]
        self._face_time(p, info, x, cy, px0, px1, run, ci)
        cap = L["cap"]
        ring = L["ring"]
        f12 = ui_font(12)
        a_idle, a_run = fade_pair(run)
        if a_idle > 0:
            draw_text(p, 14, cap, info["status"] or "止まっています", f12, alpha(TEXT_SUB, a_idle * ci),
                      max_w=L["W"] - 28)
            if info["goal"] > 0:
                draw_text(p, 14, ring.center().y(), self._face_goal_text(info, short=True), f12,
                          alpha(TEXT_SUB, a_idle * ci), max_w=ring.left() - 20)
        if a_run > 0:
            a = a_run * ci
            self._face_dot_label(p, 14, cap, self._run_label(info), a, info.get("warn") or "", max_w=L["W"] - 40)
            counted = info.get("counted")
            if counted:   # 輪の左：「数えた 18分」（数えていないときはオレンジ）
                draw_text(p, 14, ring.center().y(), f"数えた {counted[1]}分", ui_font(12, True),
                          alpha(WARN if info.get("warn") else TEXT_SUB, a), max_w=ring.left() - 20)
            else:
                draw_text(p, 14, ring.center().y(), self._face_goal_text(info, short=True), f12,
                          alpha(TEXT_SUB, a), max_w=ring.left() - 20)
        # ボタンを囲む輪：進み具合（記録中は緑で 12時から時計回り）
        p.setPen(make_pen(alpha(TRACK, ci), 4.0))
        p.setBrush(Qt.NoBrush)
        rr = ring.adjusted(2, 2, -2, -2)
        p.drawEllipse(rr)
        frac = self._face_frac(info) if run > 0.001 else 0.0
        if frac > 0.002:
            p.setPen(make_pen(alpha(ACCENT, run * ci), 4.0, cap=Qt.RoundCap))
            p.drawArc(rr, 90 * 16, -int(360 * 16 * frac))
