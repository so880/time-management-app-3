# -*- coding: utf-8 -*-
"""タスクを選ぶ板（2026-11-07：標準のコンボボックスと「何をやった？」ダイアログの代わり）

開始前に選ぶ（choose）と、終了時に何をやったか選ぶ（record）の両方に使う。
浮いている板：はっきりした影・角丸 14。上に検索欄、下に 必須／習慣／ルーレット項目 のまとまり。
開いてもほかのアプリの入力を奪わない（activate=False のときは、板をクリックしたときに初めて入力が来る）

終了時の板（record）：選んだ印（✓）の付いた行を記録する。印は行をクリック・↑↓で付き、何も選ばずに入力した
ときは入力した名前、何もなければ「勉強」。Enter と「記録する」はいつも同じ結果になる（2026-11-08）。
"""
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPalette, QPolygonF
from PySide6.QtWidgets import QLineEdit, QWidget

from .buttons import FaceButton
from .docking import screen_at
from .style import (
    ACTION_BLUE, FACE_FILL, FACE_FILL_DIM, FACE_HAIR, LINK_BLUE, PICK_SURF, SEPARATOR, TEXT_SUB, TEXT,
    draw_centered_text, draw_text, hairline, make_anim, make_pen, new_painter, paint_soft_shadow, paint_surface,
    restart_anim, ui_font,
)
from .tasks import DEFAULT_TASK, build_pick_rows

PICK_W = 304          # 板の幅
PICK_SHADOW = 18      # 板のまわりの影の余白
PICK_RADIUS = 14
PICK_ROW_H = 36
PICK_HEAD_H = 30
PICK_LIST_MAX = 300   # これより多いときはスクロール
PICK_OPEN_MS = 280    # 開く動き（ばねのように少し行きすぎて落ち着く）
PICK_CLOSE_MS = 120
NOTHING = object()    # 何も選んでいない（終了時の板）


class _PickerList(QWidget):
    """行を自分で描くリスト（ホバー・キーボードの位置・選んでいる印・スクロール）"""

    def __init__(self, picker):
        super().__init__(picker)
        self.picker = picker
        self.rows = []
        self.offset = 0.0
        self.hl = -1
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)

    @staticmethod
    def row_h(row):
        return PICK_HEAD_H if row["kind"] == "head" else PICK_ROW_H

    def content_height(self, rows=None):
        return sum(self.row_h(r) for r in (self.rows if rows is None else rows)) + 4

    def _tops(self):
        y, out = 2.0, []
        for r in self.rows:
            out.append(y)
            y += self.row_h(r)
        return out

    def selectable(self, i):
        return 0 <= i < len(self.rows) and self.rows[i]["kind"] in ("item", "free")

    def set_rows(self, rows, hl, auto_first=True):
        """auto_first=False なら、hl が無いときに先頭の行を光らせない（終了時の板で何も選んでいないとき）"""
        self.rows = rows
        self.offset = 0.0
        self.hl = hl if self.selectable(hl) else (self._first() if auto_first else -1)
        self.ensure_visible()
        self.update()

    def _first(self):
        return next((i for i in range(len(self.rows)) if self.selectable(i)), -1)

    def move_highlight(self, d):
        """キーボードの ↑↓：選べる行だけを順に（端まで行ったら反対の端へ）"""
        if not self.rows:
            return
        i = self.hl
        for _ in range(len(self.rows)):
            i = (i + d) % len(self.rows) if i >= 0 else (0 if d > 0 else len(self.rows) - 1)
            if self.selectable(i):
                self.hl = i
                break
        self.ensure_visible()
        self.update()

    def _max_offset(self):
        return max(0.0, self.content_height() - self.height())

    def ensure_visible(self):
        if not self.selectable(self.hl):
            return
        top = self._tops()[self.hl]
        bottom = top + PICK_ROW_H
        if self.hl > 0 and self.rows[self.hl - 1]["kind"] == "head":
            top -= PICK_HEAD_H   # まとまりの最初の行は見出しごと見せる
        if top < self.offset:
            self.offset = max(0.0, top)
        elif bottom > self.offset + self.height():
            self.offset = min(self._max_offset(), bottom - self.height())

    def index_at(self, y):
        y += self.offset
        for i, top in enumerate(self._tops()):
            if top <= y < top + self.row_h(self.rows[i]):
                return i
        return -1

    def mouseMoveEvent(self, e):
        i = self.index_at(e.position().y())
        if self.selectable(i) and i != self.hl:
            self.hl = i
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            i = self.index_at(e.position().y())
            if self.selectable(i):
                self.hl = i
                self.update()
                self.picker.activate_row(i)
        e.accept()

    def wheelEvent(self, e):
        self.offset = max(0.0, min(self._max_offset(), self.offset - e.angleDelta().y() / 120.0 * PICK_ROW_H * 1.5))
        self.update()
        e.accept()

    def paintEvent(self, _e):
        p = new_painter(self)
        w = float(self.width())
        hair = hairline(self)
        cur = self.picker.current
        tops = self._tops()
        p.setClipRect(QRectF(0, 0, w, self.height()))
        for i, row in enumerate(self.rows):
            y = tops[i] - self.offset
            rh = self.row_h(row)
            if y + rh < 0 or y > self.height():
                continue
            kind = row["kind"]
            if kind == "head":
                draw_text(p, 16, y + rh / 2 + 4, row["label"], ui_font(12), TEXT_SUB, max_w=w - 32)
                continue
            if kind == "empty":
                draw_text(p, 16, y + rh / 2, row["label"], ui_font(12), TEXT_SUB, max_w=w - 32)
                continue
            if i == self.hl:
                p.setPen(Qt.NoPen)
                p.setBrush(FACE_FILL)
                p.drawRoundedRect(QRectF(6, y + 1, w - 12, rh - 2), 8, 8)
            elif (i + 1 < len(self.rows) and self.rows[i + 1]["kind"] == "item" and i + 1 != self.hl
                  and kind == "item"):
                # 行の間の細い区切り線（左を少し空ける。設定アプリと同じ）
                p.setPen(make_pen(SEPARATOR, hair))
                p.drawLine(QPointF(16, y + rh - hair / 2), QPointF(w - 6, y + rh - hair / 2))
            cy = y + rh / 2
            if kind == "free":
                # 「＋」と青の文字（入力した名前で始める・記録する）
                p.setPen(make_pen(ACTION_BLUE, 1.6, cap=Qt.RoundCap))
                p.drawLine(QPointF(16, cy), QPointF(26, cy))
                p.drawLine(QPointF(21, cy - 5), QPointF(21, cy + 5))
                draw_text(p, 34, cy, row["label"], ui_font(14), ACTION_BLUE, max_w=w - 34 - 16)
                continue
            checked = cur is not NOTHING and row["value"] == cur
            later = row["value"] is None
            draw_text(p, 16, cy, row["label"], ui_font(14, checked),
                      TEXT_SUB if later and not checked else TEXT, max_w=w - 16 - 36)
            if checked:
                p.setPen(make_pen(ACTION_BLUE, 2.0, cap=Qt.RoundCap, join=Qt.RoundJoin))
                cx = w - 24
                p.drawPolyline(QPolygonF([QPointF(cx - 5, cy), QPointF(cx - 1.5, cy + 3.5),
                                          QPointF(cx + 5, cy - 4)]))
        # 隠れた行があるときだけ、右に細いスクロールの印
        total = self.content_height()
        if total > self.height() + 1:
            hgt = max(24.0, self.height() * self.height() / total)
            top = (self.height() - hgt) * (self.offset / max(1.0, total - self.height()))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            p.drawRoundedRect(QRectF(w - 5, top + 2, 3, hgt - 4), 1.5, 1.5)


class _PickButton(FaceButton):
    """板の下のボタン（主な操作は青の塗り、もう1つは青の文字だけ）"""

    def __init__(self, label, primary, parent=None):
        super().__init__(parent)
        self.label = label
        self.primary = primary

    def paintEvent(self, _e):
        p = new_painter(self)
        r = QRectF(self.rect())
        if self.primary:
            p.setPen(Qt.NoPen)
            p.setBrush(ACTION_BLUE.lighter(112) if self.underMouse() else ACTION_BLUE)
            p.drawRoundedRect(r, 10, 10)
            color = TEXT
        else:
            if self.underMouse():
                p.setPen(Qt.NoPen)
                p.setBrush(FACE_FILL_DIM)
                p.drawRoundedRect(r, 10, 10)
            color = LINK_BLUE
        draw_centered_text(p, r.center().x(), r.center().y(), self.label, ui_font(14, True), color)


class TaskPicker(QWidget):
    """タスクを選ぶ板。選んだ・記録する・閉じたは呼ぶ側の関数で知らせる：
    on_choose(名前 or None)（開始前）／on_record(名前 or None=記録しない)（終了時）／on_closed()"""

    def __init__(self, owner, on_choose, on_record, on_closed):
        super().__init__(owner, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.NoDropShadowWindowHint)
        self._on_choose = on_choose
        self._on_record = on_record
        self._on_closed = on_closed
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)   # 開いただけではほかのアプリの入力を奪わない
        self.mode = "choose"
        self.tasks = {}
        self.current = NOTHING
        self.minutes = 0
        self._was_active = False
        self._closing = False
        self._base = (0, 0)
        self._dir = 1          # 1=小窓の下に開く／-1=上に開く（動きの向き）
        self.search = QLineEdit(self)
        self.search.setObjectName("pickSearch")
        self.search.setFrame(False)
        self.search.setFont(ui_font(14))
        self.search.setTextMargins(26, 0, 6, 0)
        self.search.setClearButtonEnabled(False)
        pal = self.search.palette()
        pal.setColor(QPalette.PlaceholderText, TEXT_SUB)
        pal.setColor(QPalette.Text, TEXT)
        self.search.setPalette(pal)
        self.search.textChanged.connect(self._on_text)
        self.search.installEventFilter(self)
        self.list = _PickerList(self)
        self.ok_btn = _PickButton("記録する", True, self)
        self.ok_btn.clicked.connect(self._record)
        self.skip_btn = _PickButton("記録しない", False, self)
        self.skip_btn.clicked.connect(self._skip)
        self._anim = make_anim(self, self._on_anim, on_done=self._on_anim_done)
        self._geo = {}
        self._place_args = None

    # ---- 開く・閉じる ----
    def open(self, mode, tasks, current, anchor, align, below=True, minutes=0, activate=True):
        """anchor：小窓の面（画面の座標の QRect）。align：'l' / 'r' / 'c'（面のどちらの端にそろえるか）"""
        self.mode = mode
        self.tasks = tasks if isinstance(tasks, dict) else {}
        self.current = current
        self.minutes = minutes
        self._closing = False
        self._was_active = False
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.search.setPlaceholderText("検索・自由に入力" if mode == "choose" else "何をやった？（検索・自由に入力）")
        self._layout(self._list_height())
        self._rebuild(keep_current=True)
        self._place_args = (anchor, align, below)
        self._base, self._dir = self._place(anchor, align, below)
        self._anim.stop()
        self._on_anim(0.0)
        self.show()
        self.raise_()
        if activate:
            # 小窓のカプセルを押した（＝小窓をクリックした）ときだけ入力を受け取る
            self.activateWindow()
        self.search.setFocus()   # activate しないときも、板をクリックすればそのまま入力できる
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(1.1)
        restart_anim(self._anim, 0.0, 1.0, PICK_OPEN_MS, curve)

    def _list_height(self):
        full = build_pick_rows(self.tasks, "", self.mode)
        return int(min(PICK_LIST_MAX, max(PICK_ROW_H * 2 + 4, self.list.content_height(full))))

    def set_tasks(self, tasks):
        """開いている間に新しい一覧が届いた（本体から取り直した）：入力中の文字・選んだ印はそのままで行を作り直す"""
        tasks = tasks if isinstance(tasks, dict) else {}
        if tasks == self.tasks:
            return
        self.tasks = tasks
        if not self.isVisible() or self._closing:
            return
        self._layout(self._list_height())
        self._rebuild(keep_current=True)
        if self._place_args is not None:
            self._base, self._dir = self._place(*self._place_args)
            if self._anim.state() != QAbstractAnimation.Running:
                self._on_anim(1.0)   # 動きの途中なら、次のコマで新しい位置に描く

    def _place(self, anchor, align, below):
        """板の左上と開く向き。小窓の下（入りきらなければ上）に、画面の作業領域の中へ収める"""
        sw, sh = self.width(), self.height()
        s = PICK_SHADOW
        if align == "l":
            x = anchor.left() - s
        elif align == "r":
            x = anchor.right() + 1 - (sw - s)
        else:
            x = anchor.center().x() - sw // 2
        a = screen_at(anchor.center()).availableGeometry()
        y_below = anchor.bottom() + 1 + 6 - s
        y_above = anchor.top() - 6 - (sh - s)
        if below and y_below + sh - s > a.bottom() and y_above + s >= a.top():
            below = False
        elif not below and y_above + s < a.top():
            below = True
        y = y_below if below else y_above
        x = max(a.left() - s, min(x, a.right() + 1 - sw + s))
        y = max(a.top() - s, min(y, a.bottom() + 1 - sh + s))
        return (x, y), (1 if below else -1)

    def reveal(self):
        """終了時の板が出ているときに小窓を押した：前に出す"""
        if self.isVisible():
            self.raise_()

    def dismiss(self, animated=True):
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._anim.stop()
        if not animated:
            self._on_anim_done()
            return
        restart_anim(self._anim, 1.0, 0.0, PICK_CLOSE_MS, QEasingCurve.InCubic)

    def _on_anim(self, v):
        v = float(v)
        self.setWindowOpacity(max(0.0, min(1.0, v * 1.6)))
        x, y = self._base
        self.move(x, int(round(y - (1.0 - v) * 10 * self._dir)))   # 小窓の側から少しずれて出てくる

    def _on_anim_done(self):
        if self._closing:
            self.hide()
            self._closing = False
            self._on_closed()
        else:
            self._on_anim(1.0)

    # ---- 中の配置 ----
    def _layout(self, list_h):
        s = PICK_SHADOW
        rec = self.mode == "record"
        y = s + 12
        g = {}
        if rec:
            g["title"] = y + 11
            g["sub"] = y + 32
            y += 48
        g["search"] = QRect(s + 12, y, PICK_W - 24, 34)
        y += 34 + 6
        g["list"] = QRect(s, y, PICK_W, list_h)
        y += list_h
        if rec:
            y += 8
            half = (PICK_W - 24 - 8) // 2
            g["skip"] = QRect(s + 12, y, half, 36)
            g["ok"] = QRect(s + 12 + half + 8, y, half, 36)
            y += 36 + 12
        else:
            y += 6
        g["surface"] = QRectF(s, s, PICK_W, y - s)
        self._geo = g
        self.setFixedSize(PICK_W + 2 * s, y + s)
        self.search.setGeometry(g["search"])
        self.list.setGeometry(g["list"])
        self.ok_btn.setVisible(rec)
        self.skip_btn.setVisible(rec)
        if rec:
            self.ok_btn.setGeometry(g["ok"])
            self.skip_btn.setGeometry(g["skip"])

    def _rebuild(self, keep_current=False):
        q = self.search.text()
        rows = build_pick_rows(self.tasks, q, self.mode)
        hl = -1
        if keep_current and self.current is not NOTHING:
            hl = next((i for i, r in enumerate(rows) if r["kind"] == "item" and r["value"] == self.current), -1)
        if hl < 0 and q.strip():
            ql = q.strip().lower()   # 名前がそのまま一致する行を優先
            hl = next((i for i, r in enumerate(rows) if r["kind"] == "item" and (r["value"] or "").lower() == ql), -1)
        # 終了時の板で、何も選ばず何も入力していないときは先頭を光らせない（Enter と「記録する」を同じ結果にする）
        self.list.set_rows(rows, hl, auto_first=self.mode == "choose" or bool(q.strip()))

    def _on_text(self, _text):
        if self.mode == "record":
            self.current = NOTHING   # 入力し始めたら、入力した名前で記録する（行を押せばその名前）
        self._rebuild()

    # ---- 操作 ----
    def eventFilter(self, obj, ev):
        if obj is self.search and ev.type() == QEvent.KeyPress:
            key = ev.key()
            if key in (Qt.Key_Down, Qt.Key_Up):
                self.list.move_highlight(1 if key == Qt.Key_Down else -1)
                if self.mode == "record" and self.list.selectable(self.list.hl):
                    self.current = self.list.rows[self.list.hl]["value"]   # 終了時は ↑↓ で選んだ印も動く
                    self.list.update()
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                if self.mode == "record":
                    self._record()   # 「記録する」と同じ
                elif self.list.selectable(self.list.hl):
                    self.activate_row(self.list.hl)
                return True
            if key == Qt.Key_Escape:
                if self.mode == "choose":
                    self.dismiss()
                else:
                    self.search.clear()   # 終了時は「記録しない」を押したときだけ閉じる（計測分を失わない）
                return True
        return super().eventFilter(obj, ev)

    def activate_row(self, i):
        """行を押した（開始前は Enter も）：開始前はそれで決まり、終了時は選んだ印を付ける（記録は「記録する」・Enter）"""
        value = self.list.rows[i]["value"]
        self.current = value
        self.list.update()
        if self.mode == "choose":
            self._on_choose(value)
            self.dismiss()

    def record_choice(self):
        """終了時に記録する名前：選んだ印の行 → 入力した名前 → 「勉強」"""
        if self.current is not NOTHING and self.current:
            return self.current
        return self.search.text().strip() or DEFAULT_TASK

    def _record(self):
        task = self.record_choice()
        self.dismiss()
        self._on_record(task)

    def _skip(self):
        self.dismiss()
        self._on_record(None)

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange:
            if self.isActiveWindow():
                self._was_active = True
            elif self._was_active and self.mode == "choose" and self.isVisible() and not self._closing:
                # 開始前の板：ほかの場所を押したら閉じる（終了時の板は選ぶまで残す）
                QTimer.singleShot(0, self.dismiss)
        super().changeEvent(e)

    def mousePressEvent(self, e):
        e.accept()   # 板の余白を押しても小窓のドラッグにしない

    def paintEvent(self, _e):
        g = self._geo
        if not g:
            return
        p = new_painter(self)
        rect = g["surface"]
        # はっきりした影（浮いている部品）
        paint_soft_shadow(p, rect, PICK_RADIUS, steps=15, strength=46, spread=0.8, lift=0.5, drop=4)
        paint_surface(p, self, rect, PICK_RADIUS, PICK_SURF, FACE_HAIR)
        x0 = rect.left() + 16
        if self.mode == "record":
            draw_text(p, x0, g["title"], f"{self.minutes}分 おつかれさまでした", ui_font(15, True),
                      TEXT, max_w=rect.width() - 32)
            draw_text(p, x0, g["sub"], "何をやったか選ぶか、入力してください", ui_font(12), TEXT_SUB,
                      max_w=rect.width() - 32)
        # 検索欄（入力欄の面＋虫めがね）
        sr = QRectF(g["search"])
        p.setPen(Qt.NoPen)
        p.setBrush(FACE_FILL)
        p.drawRoundedRect(sr, 10, 10)
        p.setPen(make_pen(TEXT_SUB, 1.5, cap=Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        cx, cy = sr.left() + 15, sr.center().y() - 1
        p.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
        p.drawLine(QPointF(cx + 3.3, cy + 3.3), QPointF(cx + 6.5, cy + 6.5))
