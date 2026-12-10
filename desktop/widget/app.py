# -*- coding: utf-8 -*-
"""小窓の本体：部品（計測 TimerSession・本体との連絡 BackendClient・置き場所 DockController・
画面のふち EdgeController・面 FaceCard・タスクを選ぶ板 TaskPicker）をつなぎ、操作に応える"""
import math
import sys
import time

from PySide6.QtCore import QEasingCurve, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QMenu, QToolTip, QVBoxLayout, QWidget

import appctl

from . import fatigue, state
from .auto import RUN_LABEL as AUTO_RUN_LABEL
from .auto import TASK_LABEL as AUTO_TASK_LABEL
from .auto import AutoInbox, answer_message, answer_payload
from .auto_ui import AutoAskBubble
from .backend import COMMAND_POLL_MS, PING_MS, BackendClient, CommandPoller, send_blocking
from .calib import CalibInbox, play_tone
from .calib_ui import CalibCard
from .counted_ui import CountedCard
from .buttons import PlayButton, TaskPill, TiredButton
from .clock import fmt_clock, next_tick_ms, since_text
from .docking import DockController, screen_named
from .edge import EdgeController
from .face import FaceCard
from .geometry import DOCK_SHAPE, FACE_PAD, FACE_RADIUS, FACE_SIZE, SHAPE_DEFAULT, face_box
from .notice import NoticeInbox
from .notice_ui import AskBubble, BlockOverlay
from .picker import NOTHING, TaskPicker
from .session import (CommandInbox, TimerSession, counted_note, forced_message, live_counted,
                      live_counted_text, presence_mode_text, record_message, record_payload, recorded_minutes,
                      should_retry)
from .shapes import FACE_IN_MS, FACE_RUN_MS, MORPH_MS, MORPH_OVERSHOOT, MORPH_SLACK, STRIP_STATUS_SEC, face_layout
from .state import DOCKS, MINI_STYLES, PREF_DOCK, PREF_MINI, PREF_SCREEN
from .style import WIDGET_QSS, grab_clear, make_anim, restart_anim, text_width, ui_font

FLUSH_DELAY_MS = 8000   # 起動直後の送り直し（本体は小窓より後に起動することがあるので少し待つ）
AUTO_RECHECK_MS = 30000   # 自動の計測の保留：「あとで」にしたものを出し直すかを見る間隔
SAVE_EVERY_TICKS = 10   # 10秒ごとに計測状態を保存（強制終了されても引き継げるように）
NO_BACKEND_TEXT = "本体が起動していません（start_all.bat）"
OFFLINE_TEXT = "本体が応答しません。記録は保存し、本体の起動後に自動で送ります"

log = appctl.get_logger("quick_widget", "quick_widget.log")


class QuickWidget(QWidget):
    def __init__(self, show_when_ready=False):
        super().__init__()
        self.setWindowTitle("Focus Quick")
        # 枠なし・常に最前面（ドラッグで移動可能）
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        # 2026-11-04：表示・再起動のときにフォーカスを奪わない（入力中の文字が別のアプリから外れていた）。
        # クリックすれば普通にフォーカスは来る（タスクを選ぶ板の自由記入はそのまま使える）
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setStyleSheet(WIDGET_QSS)

        self.client = BackendClient(self)
        self.session = TimerSession()
        self.dock = state.DOCK_DEFAULT
        self.mini_style = state.MINI_STYLE_DEFAULT
        self.shape = DOCK_SHAPE.get(self.dock, SHAPE_DEFAULT)   # 形は置き場所で決まる
        self.mini = False      # 画面のふち（ミニ表示）を出しているか
        self._show_when_ready = show_when_ready

        self._drag_pos = None
        self._drag_moved = False
        self.tasks = {}
        self._status_text = ""
        self._status_at = 0.0
        # 在席の確かめの注意（本体の ping の返事 presence_warn。計測中で、カメラが使えない・暗い・授業中など
        # 席にいた分として数えられていないとき。数えていれば空）
        self._presence_warn = ""
        # 在席判定の段階（ping の返事 presence_mode・presence_from）→「記録中」の横に出す短い文（presence_mode_text）
        self._presence_mode = ""
        # 計測中の数える分（ping の返事 live：本体の services/counting.live_view）。面・画面のふちに
        # 「計測 ○分／数えた ○分」を出す（2026-12-01）
        self._live = None
        # 記録したあとの「計測 ○分のうち、数えたのは ○分。数えなかった内訳：…」の札（数えなかった分があるときだけ）
        self._counted_card = CountedCard()
        self._inflight = []        # 本体へ送っている途中の記録（控えから同じものを二重に送らない）
        self._inbox = CommandInbox()   # アプリ・スマホからの指示（同じ指示は1回だけ・選んでいる間の開始は覚える）
        # 勉強ではない状態の判定のお知らせ（指示の返事の activity）：記録だけ＝小さな質問、本番＝全画面の表示
        self._notices = NoticeInbox()
        self._ask = AskBubble(self._send_answer)
        self._block = BlockOverlay(lambda nid: self._send_answer(nid, "no"))
        # ⏱ 自動のタイマー：保留（何をしていたか答える前の自動の計測）の一覧と、答えの吹き出し（auto.py）
        self._auto = AutoInbox()
        self._auto_ask = AutoAskBubble(self._send_auto_answer, self._auto_later)
        # 📷 在席の調整の合図（指示の返事の calibration）：段階・やること・残り時間の札と、変わり目・終わりの短い音
        self._calib = CalibInbox()
        self._calib_card = CalibCard(self._calib.close)

        self.card = FaceCard(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.card)

        # ---- 面の部品：face_layout の位置に置く ----
        self.pill = TaskPill(self.card)
        self.pill.clicked.connect(self.open_picker)
        self.play_btn = PlayButton(self.card)
        self.play_btn.clicked.connect(self.toggle)
        self._face_parts = (self.pill, self.play_btn)
        # 「疲れた」（計測中だけ面に出す。押したあとしばらくは「取り消す」。2026-12-03 決定 5。widget/fatigue.py）。
        # 止まっている間は出さないので _face_parts には入れず、_layout_face で出す・隠す
        self._fatigue = fatigue.FatigueMarks()
        self.tired_btn = TiredButton(self.card, fatigue.TIP)
        self.tired_btn.set_text(fatigue.LABEL)
        self.tired_btn.clicked.connect(self._on_tired)
        self.tired_btn.hide()
        self._tired_w = TiredButton.need_width((fatigue.LABEL, fatigue.UNDO_LABEL))
        self._tired_wait = QTimer(self)
        self._tired_wait.setSingleShot(True)
        self._tired_wait.timeout.connect(self._layout_face)
        self._picker = TaskPicker(self, on_choose=self._on_pick, on_record=self._picker_record,
                                  on_closed=self._picker_closed)
        self._picker_closed_at = 0.0
        self._menu = None
        # 置き場所・掴んで動かしている間の候補の枠・画面のふち（宿主に求めるものは各クラスの説明）
        self.docker = DockController(self, face_active=lambda: not self.mini)
        self.edge = EdgeController(
            self, self.card, active=lambda: self.mini, dragging=lambda: self._drag_pos is not None,
            elapsed=self._elapsed, task=lambda: self.session.task, start_at=lambda: self.session.start_at,
            mini_style=lambda: self.mini_style, screen=self.docker.screen)
        # 止まっている ⇄ 記録中 の切り替わり（0=止まっている〜1=記録中）
        self._run_t = 0.0
        self._run_anim = make_anim(self, self._on_run_value, curve=QEasingCurve.OutCubic)
        # 中身の出方（ミニ表示から戻ったとき 0→1）
        self._face_in = 1.0
        self._face_in_anim = make_anim(self, self._on_face_in, FACE_IN_MS, QEasingCurve.OutCubic, 0.0, 1.0)
        self._status_wait = QTimer(self)
        self._status_wait.setSingleShot(True)
        self._status_wait.timeout.connect(self._layout_face)
        # 形が変わる動き（大きさは置き場所の端から伸び縮み、中身は入れ替わりに消えて出る）
        self._morph = None
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(MORPH_OVERSHOOT)
        self._morph_anim = make_anim(self, self._on_morph, MORPH_MS, curve, 0.0, 1.0, on_done=self._on_morph_done)

        # 表示の秒を進める：始めた時刻からちょうどの秒の境目で1回ずつ（1秒ごとの繰り返しでは、ずれがたまる）
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._save_ticks = 0

        # 生存通知（本体の「小窓を表示」ボタンが出す/出さないの判定に使う）
        self._ping_timer = QTimer(self)
        self._ping_timer.setInterval(PING_MS)
        self._ping_timer.timeout.connect(self._ping)
        # アプリ・スマホからの指示を1秒ごとに見に行く
        self._commands = CommandPoller(self.client, self._handle_command, ack=lambda: self._inbox.last_id)
        self._cmd_timer = QTimer(self)
        self._cmd_timer.setInterval(COMMAND_POLL_MS)
        self._cmd_timer.timeout.connect(self._commands.poll)

        # ボタンを押さずに動かしたときもマウスの位置を受け取る（画面のふちのボタンを明るくするため）
        self.setMouseTracking(True)
        self.card.setMouseTracking(True)

        self.apply_look()
        # 保存してある見た目（置き場所・ミニ表示・画面）とタスクの一覧を取りに行く（返事は後から届く）
        self.client.load_prefs(self._on_prefs)
        self.client.load_tasks(self._on_first_tasks)
        # 前回の計測（再起動で強制終了された等）を引き継ぐ／送れなかった記録を送り直す
        self._restore_session()
        self._ping()
        self._ping_timer.start()
        self._cmd_timer.start()
        # 自動の計測の保留：起動のあと一度読み、以後は指示の返事の auto_rev が変わったとき（と「あとで」の時間切れ）
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(AUTO_RECHECK_MS)
        self._auto_timer.timeout.connect(self._show_auto)
        self._auto_timer.start()
        QTimer.singleShot(FLUSH_DELAY_MS, self._load_auto_pending)

    # ---- 経過時間（始めた時刻から floor で数える。アプリの floor(今 − started_at) と同じ） ----
    def _elapsed(self):
        return self.session.elapsed()

    # ---- 起動したとき：設定・タスクの一覧・前回の計測 ----
    def _on_prefs(self, saved):
        prefs, changes = state.migrate_prefs(saved)
        if changes:
            self.client.save_prefs(changes)   # なくなったミニ表示を指していた設定を今の既定に直す
        self.dock = prefs["dock"]
        self.mini_style = prefs["mini_style"]
        self.docker.set_screen(screen_named(prefs["screen"]))
        self.shape = DOCK_SHAPE.get(self.dock, SHAPE_DEFAULT)
        self.apply_look()
        if self._show_when_ready and not self.isVisible():
            self.show()
        QTimer.singleShot(0, self._apply_dock)   # 表示直後（大きさが決まってから）に保存してある置き場所へ

    def _on_first_tasks(self, tasks, ok):
        self.tasks = tasks
        if not ok and not self.session.running:
            self._set_status(NO_BACKEND_TEXT)
        else:
            self._layout_face()   # 習慣の目標の分数が届いた

    def _restore_session(self):
        plan = self.session.restore()
        if plan[0] == "resume":
            _kind, elapsed, task = plan
            auto = self.session.resume_auto
            if task and not auto:
                self.select_task(task)
            self.start(resume_sec=elapsed, auto=auto)
            self._set_status(f"再起動前の計測（{fmt_clock(elapsed, pad=True)}）を引き継ぎました")
            return
        if plan[1]:
            # 本体は小窓より後に起動することがあるので少し待ってから送る（失敗しても ping のたびに送り直す）
            QTimer.singleShot(FLUSH_DELAY_MS, self._flush_pending)

    # ---- 記録を送る（記録は session が先に控えに置いている。送れたら・受け付けられなかったら外す） ----
    def _send_record(self, item, on_done):
        """on_done(Reply)。つながらない・本体の不調（5xx）なら控えに残す（ping のたびに送り直す）"""
        self._inflight.append(item)

        def done(r):
            if item in self._inflight:
                self._inflight.remove(item)
            if r.ok or not should_retry(r.status):
                state.remove_sent([item])
                if not r.ok:
                    log.error("本体が記録を受け付けませんでした（捨てます）: %s %s", r.status, item)
            else:
                log.warning("記録を送れませんでした（控えに残して送り直します）: %s", item)
            on_done(r)

        self.client.record(record_payload(item), done)

    def _flush_pending(self):
        """送れなかった記録を送り直す（選んでいる途中の仮の記録・送っている途中のものは送らない）"""
        items = state.pending_to_send(awaiting=self.session.awaiting is not None, exclude=self._inflight)
        if not items:
            return
        left = {"n": len(items), "minutes": 0}

        def one(item):
            def done(r):
                if r.ok:
                    left["minutes"] += recorded_minutes(item, r.data)
                left["n"] -= 1
                if left["n"] == 0 and left["minutes"] > 0 and not self.session.running:
                    self._set_status(f"前回の計測 {left['minutes']}分を記録しました")
            return done

        for item in items:
            self._send_record(item, one(item))

    # ---- アプリとの連絡 ----
    def _ping(self):
        """生存通知。計測中なら「何を・いつから」も送り、アプリ側にリアルタイム表示させる（中身は送る瞬間の状態）"""
        self.client.ping(self.session.ping_payload, self._on_ping)

    def _push_state(self):
        """開始・終了・記録の直後：アプリの表示がすぐ変わるよう状態だけを先に送り、続けて ping も送る"""
        self.client.push_state(self.session.ping_payload)
        self._ping()

    def _on_ping(self, r):
        if not r.ok:
            return  # 本体未起動時は無視
        data = r.data if isinstance(r.data, dict) else {}
        warn = str(data.get("presence_warn") or "")
        mode = presence_mode_text(data.get("presence_mode"), data.get("presence_from"))
        live = data.get("live") if isinstance(data.get("live"), dict) and self.session.running else None
        if warn != self._presence_warn or mode != self._presence_mode or live != self._live:
            self._presence_warn = warn
            self._presence_mode = mode
            self._live = live
            self._layout_face()
            self._push_counting()
        self._flush_pending()  # 本体が応答した：送れなかった記録があれば送る
        # アプリ・スマホからの指示は /api/widget/command（1秒ごとの CommandPoller）だけで受け取る

    def _push_counting(self):
        """画面のふち（ミニ表示）に「数えた ○分」と、数えていないときの注意を渡す"""
        running = self.session.running
        short = live_counted_text(self._live, self._elapsed(), auto=bool(self.session.auto), short=True) if running else ""
        self.card.set_counting(short, self._presence_warn if running else "")
        if self.mini:
            self.edge.push_info()

    def _handle_command(self, reply):
        """アプリからの「この習慣でタイマー開始」（習慣の全画面ロック → 小窓で開始）・
        アプリ／スマホからの「止めて記録」。同じ指示は1回だけ実行する（CommandInbox）。
        勉強ではない状態の判定のお知らせ（activity）もここで受け取る（本番のタイマーの停止は、ふつうの stop の指示で届く）"""
        if isinstance(reply, dict):
            self._handle_notice(reply.get("activity"))
            self._handle_calibration(reply.get("calibration"))
            if self._auto.rev_changed(reply.get("auto_rev")):
                self._load_auto_pending()   # 自動の計測の保留が変わった
        action = self._inbox.decide(reply, self.session.running, self.session.awaiting is not None,
                                    auto=self.session.auto)
        if action is None:
            return
        if action[0] == "stop":
            self.stop(remote=True)
        elif action[0] == "forced_stop":
            self.stop(remote=True, forced=action[1])
        elif action[0] == "auto_stop":
            self.stop(remote=True, auto_note=action[1])
        elif action[0] == "auto_start":
            self._start_auto(action[2])
        elif action[0] == "restart":
            self._restart_manual(action[1])
        else:
            self._start_remote(action[1])

    # ---- ⏱ 自動のタイマー（本体の services/autotimer が始める・止める。小窓では記録しない） ----
    def _start_auto(self, auto):
        """本体からの「自動で始める」。開始の時刻は本体が決めた時刻にさかのぼる。前には出さない（入力を奪わない）"""
        if not self.session.can_start():
            return
        if self._picker.isVisible():
            self._picker.dismiss(animated=False)
        self.select_task(None)
        self.start(auto=auto.get("id"), start_at=auto.get("started_at"))

    def _restart_manual(self, task):
        """自動の計測の間に、手で項目を選んだ（小窓・アプリ）：自動の計測を止めて（本体が保留にする）、手のタイマーで始め直す"""
        if self.session.running and self.session.auto:
            self.stop(remote=True)
        self._start_remote(task)

    def _on_pick(self, name):
        """開始前の板で選んだ。自動の計測の間なら、その項目で手のタイマーを始め直す"""
        if self.session.running and self.session.auto:
            if name:
                self._restart_manual(name)
            return
        self.select_task(name)

    def _load_auto_pending(self):
        def done(r):
            if r.ok:
                self._auto.update(r.data)
                self._show_auto()
        self.client.get("/api/autotimer/pending", done)

    def _show_auto(self):
        """答え待ちの保留があれば吹き出しで聞く（フォーカスは取らない）。無ければ隠す"""
        now = time.time()
        item = self._auto.to_ask(now)
        if item is None:
            self._auto_ask.hide_item()
            return
        self._auto_ask.show_item(item, self._auto.habits, self._auto.left(now), self)

    def _send_auto_answer(self, item, choice, habit):
        pid = str(item.get("id") or "")
        self._auto.answered(pid)

        def done(r):
            if r.ok:
                self._set_status(answer_message(choice, habit, r.data))
            else:
                detail = r.data.get("detail") if isinstance(r.data, dict) else ""
                self._set_status(f"答えを送れませんでした（{detail or r.status}）")
            self._push_state()       # アプリの今日の勉強時間・習慣を読み直させる
            self._load_auto_pending()
        self.client.send("/api/autotimer/answer", answer_payload(item, choice, habit), done)

    def _auto_later(self, item):
        self._auto.snooze(str(item.get("id") or ""), time.time())
        self._show_auto()

    def _handle_notice(self, notice):
        action = self._notices.decide(notice)
        if action is None:
            return
        if action[0] == "ask":
            self._ask.ask(action[1], self)
        elif action[0] == "block":
            self._ask.hide()
            self._block.show(action[1])
        else:
            self._ask.hide()

    def _handle_calibration(self, cue):
        """在席の調整の合図（calib.py）。札は小窓の近く（ほかの吹き出しと重ならない所）に出す。前には出すがフォーカスは取らない"""
        action = self._calib.decide(cue)
        if action is None:
            return
        if action[0] == "hide":
            self._calib_card.hide_cue()
            return
        if action[0] == "show":
            self._calib_card.show_cue(action[1], self, avoid=(self._auto_ask, self._ask))
        play_tone(action[2], log)

    def _send_answer(self, nid, value):
        """「合っていましたか」・「判定が違っていた」の答えを本体へ（記録するだけ。判定・数え方は変わらない）"""
        self._notices.answered()

        def done(r):
            if not r.ok:
                log.warning("判定への答えを送れませんでした（%s）: %s %s", r.status, nid, value)
        self.client.send("/api/activity/answer", {"id": nid, "answer": value}, done)

    def _start_remote(self, task):
        if not self.session.can_start():
            return
        self.select_task(task)
        self.showNormal()
        self.raise_()   # 前に出すだけ。activateWindow() はしない（入力中のアプリからフォーカスを奪わないため）
        self.start()

    def select_task(self, name):
        self.pill.set_task(self.session.select(name))
        self._layout_face()

    def closeEvent(self, e):
        # 計測中に閉じた・何をやったか選ぶ前に閉じた：その時点までを記録してから終了
        # （記録が消えて悔しい思いをしないための保険。送れなければ控えに残り、次の起動で送る）
        if self.session.awaiting is not None:
            self._picker.dismiss(animated=False)
        records = self.session.close()
        self._timer.stop()
        self._ping_timer.stop()
        self._cmd_timer.stop()
        self.client.abort_all()   # 送っている途中のもの（指示の問い合わせ等）を取りやめる。記録は控えに残っている
        for item in records:
            r = send_blocking("/api/logs", record_payload(item))
            if r.ok or not should_retry(r.status):
                state.remove_sent([item])
        send_blocking("/api/widget/bye", {})   # 閉じたことを本体へ通知（「小窓を表示」ボタンをすぐ出せるように）
        self.docker.close()
        self._ask.close()
        self._auto_ask.close()
        self._calib_card.close()
        self._counted_card.close()
        self._block.close_all(False, forced=True)
        super().closeEvent(e)

    # ---- 見た目の適用（形×ミニ状態） ----
    def apply_look(self):
        self.card.set_look(self.shape, self.mini, self.mini_style, self.session.running)
        self.edge.sync_poll()
        if self.mini:
            # 画面のふち：部品は使わず FaceCard が描く。大きさはホバーに合わせて変える
            for w in self._face_parts:
                w.hide()
            self.tired_btn.hide()
            self.setMinimumSize(1, 1)
            self.setMaximumSize(16777215, 16777215)
            self.edge.push_info()
            self.edge.place()
        else:
            w, h = face_box(self.shape)
            self.setMinimumSize(w, h)
            self.setMaximumSize(w, h)
            for wd in self._face_parts:
                wd.setVisible(self._morph is None)
            self._layout_face()
        self.card.setToolTip("" if self.mini else
                             "計測中は面をクリックでミニ表示。掴んで動かすと置き場所に合わせて形が変わる（右クリックで閉じる）")
        self.update()
        if self.isVisible() and not self.mini:
            self.docker.ensure_on_screen()  # 大きさを変えて画面外にはみ出したら押し戻す

    def _apply_dock(self):
        if self.mini:
            self.edge.place()   # 置き場所（右上など）は使わず、置いた画面の上端の中央に付く（置き場所はそのまま）
            self.edge.push_info()
            return
        if self._morph is not None:
            return
        w, h = face_box(self.shape)
        t = self.docker.targets(size=(w, h)).get(self.dock)
        if t:
            self.docker.set_geom(t[0], t[1], w, h)

    def _snap_dock(self, target=None, screen=None):
        """掴んで離した：指していた置き場所（と画面）に吸い付き、形もその置き場所のものにする"""
        if self.mini:
            self._apply_dock()   # 画面のふちは掴んで離すと上端の中央へ戻る
            return
        if self.docker.set_screen(screen):
            self.client.save_prefs({PREF_SCREEN: screen.name()})
        best = target if target in DOCKS else self.docker.nearest(QCursor.pos(), self.dock)
        if best != self.dock:
            self.dock = best
            self.client.save_prefs({PREF_DOCK: best})
        self._morph_to(DOCK_SHAPE[self.dock])   # 置き場所の形に変える（同じ形なら置き場所へ寄せるだけ）

    def _stop_morph(self):
        """形の変わる途中なら、すぐに終わりの状態にする"""
        if self._morph is not None:
            self._morph_anim.stop()
            self._on_morph_done()

    def _morph_to(self, name):
        """形を変える。面の大きさを置き場所の端から伸び縮みさせ（少し行きすぎて落ち着く）、中身は入れ替わりに出す"""
        self._stop_morph()
        if name == self.shape:
            self._apply_dock()
            return
        old = self.shape
        if self.mini or not self.isVisible():
            self.shape = name
            self.apply_look()
            self._apply_dock()
            return
        ow, oh = FACE_SIZE[old]
        nw, nh = FACE_SIZE[name]
        pix = self.card.grab(QRect(FACE_PAD, FACE_PAD, ow, oh))
        self.shape = name
        self._morph = {"from_size": (ow, oh), "to_size": (nw, nh),
                       "from_r": FACE_RADIUS[old], "to_r": FACE_RADIUS[name],
                       "to_shape": name, "anchor": self.docker.anchor(self.dock),
                       "pix": pix, "t": 0.0}
        for wd in self._face_parts:
            wd.hide()
        self.tired_btn.hide()
        self.card.set_look(self.shape, False, self.mini_style, self.session.running)
        self._layout_face()   # 新しい形の中身（動きの後半で薄く出す）
        # 新しい形の押せる部品も、動きの間は絵として一緒に薄く出す（最後に本物の部品に入れ替える）
        self._morph["parts"] = [(QPointF(wd.geometry().topLeft()) - QPointF(FACE_PAD, FACE_PAD), grab_clear(wd))
                                for wd in self._face_parts if wd is not self.pill or not self._strip_status_on()]
        W = int(math.ceil(max(ow, nw))) + FACE_PAD * 2 + MORPH_SLACK
        H = int(math.ceil(max(oh, nh))) + FACE_PAD * 2 + MORPH_SLACK
        x, y = self.docker.targets(size=(W, H))[self.dock]
        self.docker.set_geom(x, y, W, H)
        self.card.set_morph(self._morph)
        self._morph_anim.start()

    def _on_morph(self, v):
        if self._morph is not None:
            self._morph["t"] = float(v)
            self.card.set_morph(self._morph)

    def _on_morph_done(self):
        if self._morph is None:
            return
        self._morph = None
        self.card.set_morph(None)
        self._face_in = 1.0
        self.apply_look()
        self._apply_dock()

    # ---- 面：部品の置き場所・表示内容・動き ----
    def _goal_minutes(self):
        """選んだタスクが今日の習慣なら、本体が決めた目標の分数（need_minutes）。わからなければ 0"""
        task = self.session.task
        if not task or not isinstance(self.tasks, dict):
            return 0
        return int((self.tasks.get("habit_minutes") or {}).get(task) or 0)

    def _status_shown(self):
        return self._status_text if not self.session.running and self._status_at > 0 else ""

    def _strip_status_on(self):
        """細いバーで、状態の文（記録しました 等）をカプセルの場所に出している間"""
        return (self.shape == "strip" and not self.session.running and self._run_t < 0.01
                and bool(self._status_shown())
                and time.monotonic() - self._status_at < STRIP_STATUS_SEC)

    def _layout_face(self):
        if self.mini:
            return
        elapsed = self._elapsed()
        time_w = text_width(ui_font(17, True), fmt_clock(elapsed))
        L = face_layout(self.shape, self._run_t, self.pill.face_need_width(), time_w, self._tired_w)
        for wd, r in ((self.pill, L["pill"]), (self.play_btn, L["btn"]), (self.tired_btn, L["tired"])):
            wd.setGeometry(QRect(int(round(FACE_PAD + r.x())), int(round(FACE_PAD + r.y())),
                                 int(round(r.width())), int(round(r.height()))))
        strip_status = self._strip_status_on()
        if self._morph is None:
            self.pill.setVisible(not strip_status)
            # 「疲れた」は記録中だけ（切り替わりの途中は、時間の欄が開ききってから出す）
            self.tired_btn.setVisible(self.session.running and self._run_t > 0.6)
            self.tired_btn.set_text(self._fatigue.label(time.time()))
        self.play_btn.set_run(self._run_t)
        auto = bool(self.session.running and self.session.auto)
        self.card.set_face({
            "layout": L, "run": self._run_t, "in": self._face_in,
            "elapsed": elapsed, "running": self.session.running, "goal": self._goal_minutes(),
            "since": since_text(self.session.start_at), "task": AUTO_TASK_LABEL if auto else (self.session.task or ""),
            "status": self._status_shown(),
            "strip_status": strip_status,
            "warn": self._presence_warn if self.session.running else "",
            "mode": self._presence_mode if self.session.running else "",
            # 「計測 ○分／数えた ○分」（自動の計測・古い本体なら None）
            "counted": live_counted(self._live, elapsed, auto) if self.session.running else None,
            "run_label": AUTO_RUN_LABEL if auto else "",   # 自動で計測中（答えるまで数えません）
        })

    def _animate_run(self, target):
        """止まっている ⇄ 記録中 の切り替わり（時間が大きくなる・▶ が ■ に・細いバーは時間の欄が開く）"""
        self._run_anim.stop()
        if not self.isVisible() or self.mini:
            self._on_run_value(target)
            return
        restart_anim(self._run_anim, self._run_t, target, FACE_RUN_MS * abs(target - self._run_t))

    def _on_run_value(self, v):
        self._run_t = float(v)
        self._layout_face()

    def _face_appear(self):
        """ミニ表示から戻ったとき：中身を少し下からふわっと出す"""
        if self.mini:
            return
        self._face_in_anim.stop()
        self._face_in = 0.0
        self._face_in_anim.start()

    def _on_face_in(self, v):
        self._face_in = float(v)
        self._layout_face()

    def _set_status(self, text):
        """状態の文（記録しました・本体が未起動 等）。止まっている間だけ面に出す"""
        self._status_text = text or ""
        self._status_at = time.monotonic() if self._status_text else 0.0
        if not self.mini:
            self._layout_face()
            if self.shape == "strip":
                self._status_wait.start(STRIP_STATUS_SEC * 1000 + 50)

    def _show_menu(self, gpos):
        """右クリックのメニュー（小窓を閉じる だけ）"""
        m = QMenu(self)
        m.addAction("閉じる", self.close)
        self._menu = m
        m.popup(gpos)

    def set_mini_style(self, name):
        if name not in MINI_STYLES or name == self.mini_style:
            return
        self.mini_style = name
        self.client.save_prefs({PREF_MINI: name})
        if self.mini:
            self.edge.reset_hover()   # 行きすぎた値・中身を次の見た目に持ち込まない
            self.apply_look()
            QTimer.singleShot(0, self._apply_dock)
            self.edge.enter()

    # ---- タスクを選ぶ板 ----
    def _refresh_tasks(self):
        """最新の一覧を取り直す（アプリで変えた必須・習慣も出る）。本体が応答しなければ前のまま。
        開いている板には届いたときに反映する"""
        def done(fresh, ok):
            if not ok:
                return
            self.tasks = fresh
            if self._picker.isVisible():
                self._picker.set_tasks(fresh)
            self._layout_face()   # 習慣の目標が変わっていれば出し直す
        self.client.load_tasks(done)

    def _open_picker(self, mode, activate, minutes=0):
        ax = self.docker.anchor(self.dock)
        current = self.session.task if mode == "choose" else NOTHING
        self.pill.set_open(mode == "choose")
        self._picker.open(mode, self.tasks, current, self.docker.face_global_rect(self.shape), ax[0],
                          below=ax[1] != "b", minutes=minutes, activate=activate)

    def open_picker(self):
        """カプセルを押した：開始前に何をやるか選ぶ（もう一度押すと閉じる）。
        自動の計測の間も開ける（選ぶと、その項目で手のタイマーを始め直す）"""
        if (self.session.running and not self.session.auto) or self.session.awaiting is not None:
            if self.session.awaiting is not None:
                self._picker.reveal()
            return
        if self._picker.isVisible():
            self._picker.dismiss()
            return
        if time.monotonic() - self._picker_closed_at < 0.3:
            return   # カプセルを押した瞬間にほかを押したとみなして閉じた直後：開き直さない
        self._open_picker("choose", activate=True)
        self._refresh_tasks()   # 開くたびに最新の一覧（届いたら板に反映）

    def _picker_record(self, task):
        """終了時の板で選んだ（task=None は「記録しない」）"""
        if self.session.awaiting is not None:
            self._finish_record(task)

    def _picker_closed(self):
        self._picker_closed_at = time.monotonic()
        self.pill.set_open(False)

    # ---- ミニ表示（実行中に小さくする／クリックで戻す） ----
    def set_mini(self, on):
        on = bool(on)
        if on:
            self._stop_morph()
            if self._picker.isVisible() and self._picker.mode == "choose":
                self._picker.dismiss(animated=False)
        self.mini = on
        self.edge.reset_hover()
        self.apply_look()
        QTimer.singleShot(0, self._apply_dock)
        if self.mini:
            self.edge.enter()
        else:
            self._face_appear()

    def enterEvent(self, e):
        if self.mini:
            self.edge.hover_check()   # 帯の判定にまとめる（窓の出入りはきっかけに使うだけ）
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self.mini:
            self.edge.leave()
        super().leaveEvent(e)

    # ---- 疲れた（記録だけ。タイマーは止めない） ----
    def _on_tired(self):
        now = time.time()
        act = self._fatigue.action(now)
        if act is None or not self.session.running:
            return
        self._fatigue.busy = True
        kind, path = act

        def done(r):
            if kind == "mark":
                text = self._fatigue.marked(r.data, time.time()) if r.ok else self._fatigue.failed(r.status)
                if r.ok:   # 取り消しの時間が過ぎたら「疲れた」に戻す
                    self._tired_wait.start(int(max(0.0, self._fatigue.until - time.time()) * 1000) + 50)
            else:
                text = self._fatigue.undone(r.ok)
            self._layout_face()
            self._tired_tip(text)
        if kind == "mark":
            self.client.send(path, {}, done)
        else:
            self.client.request("DELETE", path, done)

    def _tired_tip(self, text):
        """押した結果の短い文を、ボタンの近くに数秒だけ出す（計測中は面に状態の文を出す場所がないため）"""
        if self.tired_btn.isVisible():
            QToolTip.showText(self.tired_btn.mapToGlobal(self.tired_btn.rect().bottomLeft()), text, self.tired_btn,
                              self.tired_btn.rect(), 4000)

    # ---- スタート / ストップ ----
    def toggle(self):
        if self.session.awaiting is not None:
            self._picker.reveal()   # 何をやったか選んでいる途中：板を前に出す
        elif not self.session.running:
            self.start()
        else:
            self.stop()

    def start(self, resume_sec=0, auto=None, start_at=None):
        if not self.session.can_start():
            return
        if self._picker.isVisible():
            self._picker.dismiss(animated=False)
        self.session.start(resume_sec, auto=auto, start_at=start_at)
        if self.session.auto:
            self.pill.set_task(AUTO_TASK_LABEL)   # 名前の欄に「自動で計測中」（押すと項目を選んで始め直せる）
        self.pill.setEnabled(bool(self.session.auto))
        self._set_status("")
        self._counted_card.hide()   # 前の記録の札は、次の計測を始めたら消す
        self._live = None
        self.card.set_running(True)
        self._push_counting()
        self._animate_run(1.0)
        self._schedule_tick()
        self._push_state()  # 開始を即座にアプリへ知らせる（started_at つき）

    def stop(self, remote=False, forced=None, auto_note=""):
        """終了。アプリへはすぐ知らせ、それから記録する（「何をやった？」を選ぶ間もアプリは止まった表示になる）。
        remote=True（アプリ・スマホからの指示）のときは、選ぶ板を出してもほかのアプリの入力を奪わない。
        forced（本体が自動で止めた手のタイマー {"reason", "cut_at"}）のときは尋ねずに、区切りまでの分を記録する。
        auto_note（本体が自動の計測を止めたときの文：保留を作ったか・作らなかった理由）は、自動の計測を止めたときに出す"""
        outcome = self.session.stop_forced(forced.get("cut_at")) if forced else self.session.stop()
        if outcome is None:
            return
        self._timer.stop()
        self._live = None
        self._presence_warn = ""
        self._push_state()  # 終了を即座にアプリへ知らせる（記録の前。選ぶ板を開いている間も待たせない）
        if self.mini:
            self.set_mini(False)  # 選ぶ板・記録の文が見えるように元の大きさへ
        self.card.set_running(False)
        self._push_counting()
        self._animate_run(0.0)
        if outcome[0] == "auto":
            # 自動の計測：小窓では記録しない。保留にしたかは本体が決める（保留があれば吹き出しで「何をしていましたか」を聞く）。
            # 本体が止めたときは、保留を作ったか・作らなかった理由の文が届く。手で止めたときは、保留ができたら吹き出しが出る
            self._set_status(auto_note or "自動の計測を止めました")
            self._reset_after_stop()
            self._load_auto_pending()
            return
        if outcome[0] == "empty":
            self._set_status(f"{forced['reason']}ので止めました（記録する時間はありません）")
            self._reset_after_stop()
            return
        if outcome[0] == "await":
            # あとで決めるで開始 → 何をやったか選ぶ。選ぶ間は仮の記録（勉強）を控えに置いてある
            minutes = outcome[1]
            self._set_status(f"{minutes}分 何をやったか選んでください")
            self._open_picker("record", activate=not remote, minutes=minutes)
            self._refresh_tasks()   # 最新の一覧（届いたら板に反映）
            return
        self._record_and_reset(outcome[1], reason=forced.get("reason") if forced else "",
                               resume=bool(forced and forced.get("resume")))

    def _finish_record(self, task):
        """何をやったか選び終えた（task=None は「記録しない」）：仮の記録を本当の記録に置き換えて送る"""
        item = self.session.finish(task)
        if item is None:
            self._set_status("記録せずに終了しました")
            self._reset_after_stop()
        else:
            self._record_and_reset(item)
        queued = self._inbox.take_queued(self.session.can_start())
        if queued:
            self._start_remote(queued)   # 選んでいる間に届いた「開始」の指示
        else:
            self._push_state()   # 選び終えた（「記録しない」も）：アプリの「小窓で記録を選んでください」を消す

    def _record_and_reset(self, item, reason="", resume=False):
        """記録を送る。面はすぐ次の計測に備え、記録の結果（本体が実際に記録した分数）は返事が来たら出す。
        reason（本体が自動で止めた理由）があれば、止めたことも一緒に出す。
        resume（席を離れて止めた）なら同じ項目を選んだままにし、札で「▶ で続きから」を知らせる（2026-12-01）"""
        def done(r):
            if r.ok:
                self._set_status(forced_message(reason, item, r.data) if reason else record_message(item, r.data))
                if resume:
                    self._show_resume(item, reason, r.data)
                else:
                    self._show_counted(item, r.data)
            elif should_retry(r.status):
                self._set_status(OFFLINE_TEXT)
            else:
                self._set_status(f"本体が記録を受け付けませんでした（{r.status}）")
            self._push_state()  # 記録したことをアプリへ知らせる（今日の勉強時間の表示を更新させる）
        self._send_record(item, done)
        self._reset_after_stop()
        if resume and item.get("task"):
            self.select_task(item["task"])   # ▶ を押すと同じ項目を新しい計測として始める（止まっていた間は数えない）

    def _show_resume(self, item, reason, reply):
        """席を離れて止めた：「席を離れたので 10:05 で止めました」「計測 ○分・数えたのは ○分」と、続きから始める方法"""
        task = item.get("task") or "勉強"
        title = forced_message(reason, item, reply).split("。")[0]
        c = reply.get("counted") if isinstance(reply, dict) else None
        if isinstance(c, dict) and c.get("measured_min"):
            text = f"計測 {int(c['measured_min'])}分・数えたのは {int(c.get('credited_min') or 0)}分"
            if c.get("uncounted_min"):
                text = str(c.get("text") or text)
        else:
            text = f"「{task}」{recorded_minutes(item, reply)}分を記録しました"
        self._counted_card.show_text(title, text, self, avoid=(self._auto_ask, self._ask, self._calib_card),
                                     hint=f"席に戻ったら ▶ で「{task}」を続きから始められます（止まっていた間は数えません）")

    def _show_counted(self, item, reply):
        """数えなかった分があれば、内訳の札を出す（「計測 205分のうち、数えたのは 6分。数えなかった内訳：…」）"""
        _short, full = counted_note(reply)
        if full:
            task = item.get("task") or "勉強"
            self._counted_card.show_text(f"「{task}」を記録しました", full, self,
                                         avoid=(self._auto_ask, self._ask, self._calib_card))

    def _reset_after_stop(self):
        self._fatigue.reset()
        self.session.reset()
        self.select_task(None)
        self.pill.setEnabled(True)
        self._refresh_tasks()   # 選択肢を最新化
        self._layout_face()

    def _schedule_tick(self):
        if self.session.running and self.session.start_at is not None:
            self._timer.start(next_tick_ms(self.session.start_at))

    def _tick(self):
        if not self.session.running or self.session.start_at is None:
            return
        self._save_ticks += 1
        if self._save_ticks % SAVE_EVERY_TICKS == 0:
            self.session.save()
        if self.mini:
            if self._elapsed() % 60 == 0:
                self._push_counting()   # 試運転の日の「数えた ○分」は計測の分と一緒に進む
            self.edge.tick(self._elapsed())
        else:
            self._layout_face()   # 時間・進み具合（細いバーは桁が増えると時間の欄が広がる）
        self._schedule_tick()

    # ---- 枠なしウィンドウのドラッグ移動（ミニ表示はクリックで復帰） ----
    def mousePressEvent(self, e):
        if self._morph is not None:
            e.accept()
            return
        if e.button() == Qt.RightButton and self.mini:
            # ミニ表示中の右クリック：見た目の切替（時間つき ⇄ 線だけ）
            i = MINI_STYLES.index(self.mini_style) if self.mini_style in MINI_STYLES else 0
            self.set_mini_style(MINI_STYLES[(i + 1) % len(MINI_STYLES)])
            e.accept()
            return
        if e.button() == Qt.RightButton:
            self._show_menu(e.globalPosition().toPoint())
            e.accept()
            return
        if e.button() == Qt.LeftButton:
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._drag_moved = False
            e.accept()

    def _edge_button_at_event(self, e):
        return self.card.edge_button_at(self.card.mapFrom(self, e.position().toPoint()))

    def mouseMoveEvent(self, e):
        if self._drag_pos is not None and (e.buttons() & Qt.LeftButton):
            pos = e.globalPosition().toPoint()
            if (pos - self._drag_pos - self.frameGeometry().topLeft()).manhattanLength() > 4:
                self._drag_moved = True
            if self._drag_moved and self._picker.isVisible() and self._picker.mode == "choose":
                self._picker.dismiss(animated=False)
            self.move(pos - self._drag_pos)
            if self._drag_moved and not self.mini and self._morph is None:
                self.docker.show_ghosts(pos, self.dock)   # 行き先の候補と、離したときの形を見せる
            e.accept()
        elif self.mini and self._drag_pos is None:
            self.edge.set_hot(self._edge_button_at_event(e))

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        act = self._edge_button_at_event(e) if self.mini and not self._drag_moved else None
        if act == "stop":
            self._drag_pos = None
            self._drag_moved = False
            self.stop()   # 普段の「■」と同じ（元の大きさに戻してから記録する）
            return
        if self.mini and not self._drag_moved:
            self.set_mini(False)  # ミニ表示をクリック（「元の大きさ」も同じ）→ 元の大きさに戻す
        elif not self.mini and self.session.running and not self._drag_moved and self._drag_pos is not None:
            self.set_mini(True)   # 計測中に面（ボタン以外）をクリック → ミニ表示
        elif self._drag_moved:
            target, screen = self.docker.hide_ghosts()
            self._snap_dock(target, screen)   # 指していた置き場所（と画面）に吸い付き、形もそこのものにする
        self._drag_pos = None
        self._drag_moved = False


def main():
    app = QApplication(sys.argv)
    log.info("小窓を起動しました")
    w = QuickWidget(show_when_ready=True)   # 保存してある置き場所が届いてから出す（一瞬ほかの場所に出ない）
    code = app.exec()
    del w   # QApplication より先に片付ける
    sys.exit(code)
