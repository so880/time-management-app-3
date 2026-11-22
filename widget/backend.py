# -*- coding: utf-8 -*-
"""本体（FastAPI）との連絡。接続先は appctl.backend_url()（番号は backend/data/runtime.json。8000 を直接書かない）

通信はすべて Qt の通信部品（QNetworkAccessManager）で送り、返事は関数で受け取る（返事を待つ間も画面は止まらない）。
例外は小窓を閉じるときの最後の記録と「閉じた」知らせだけ：窓が消えたあとは返事を受け取れないので、
短い待ち時間で待つ（appctl.api_post。送れなかった記録は控えに残り、次の起動で送り直す）。

返事は Reply(ok, status, data)：
  ok     … 本体が成功（2xx）を返した
  status … HTTP の番号。つながらない・時間切れ・取りやめは 0
  data   … 返事の JSON（読めなければ None）
"""
import json
import logging
from typing import Callable, NamedTuple

from PySide6.QtCore import QByteArray, QObject, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

import appctl

from .tasks import collect_tasks

PING_MS = 20000            # 生存通知の間隔（開始・終了のときはすぐに送る）
COMMAND_POLL_MS = 1000     # アプリ・スマホからの指示を見に行く間隔
COMMAND_TIMEOUT_MS = 900
DEFAULT_TIMEOUT_MS = 3000
PING_TIMEOUT_MS = 2000
# 記録は、本体が保存したあとで返事が遅れても「失敗」とみなして控えから送り直さないよう、待ち時間を長めにする
# （送り直しても、本体は同じ計測を二度は記録しない：widget_sessions の「使用済み」）
RECORD_TIMEOUT_MS = 15000
CLOSE_TIMEOUT_SEC = 3.0    # 閉じるときに待つ長さ（記録1件・閉じた知らせ）

log = logging.getLogger("quick_widget")


class Reply(NamedTuple):
    ok: bool
    status: int
    data: object


def api(path: str) -> str:
    return appctl.backend_url() + path


class BackendClient(QObject):
    """本体への送受信（画面を止めない）。送っている途中の返事は abort_all() でまとめて取りやめられる"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._net = QNetworkAccessManager(self)
        self._pending = set()
        self._closed = False
        self._ping_busy = False
        self._ping_again = None
        self._state_busy = False
        self._state_again = None

    # ---- 送る・受け取る（基本） ----
    def request(self, method: str, path: str, on_done: Callable[[Reply], None] | None = None,
                payload=None, timeout_ms: int = DEFAULT_TIMEOUT_MS):
        if self._closed:
            return
        req = QNetworkRequest(QUrl(api(path)))
        req.setTransferTimeout(int(timeout_ms))
        if payload is None:
            reply = self._net.get(req) if method == "GET" else self._net.sendCustomRequest(req, method.encode())
        else:
            req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            body = QByteArray(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            if method == "POST":
                reply = self._net.post(req, body)
            elif method == "PUT":
                reply = self._net.put(req, body)
            else:
                reply = self._net.sendCustomRequest(req, method.encode(), body)
        self._pending.add(reply)
        reply.finished.connect(lambda r=reply: self._finished(r, path, on_done))

    def _finished(self, reply, path, on_done):
        self._pending.discard(reply)
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        status = int(status) if status is not None else 0
        data = None
        raw = bytes(reply.readAll())
        if raw.strip():
            try:
                data = json.loads(raw.decode("utf-8"))
            except ValueError:
                log.warning("本体の返事が JSON ではありません: %s", path)
        ok = reply.error() == QNetworkReply.NetworkError.NoError and 200 <= status < 300
        if not ok and status >= 400:
            log.warning("本体が %s に %d を返しました: %s", path, status, raw[:300].decode("utf-8", "replace"))
        reply.deleteLater()
        if on_done is not None and not self._closed:
            on_done(Reply(ok, status, data))

    def get(self, path, on_done, timeout_ms=DEFAULT_TIMEOUT_MS):
        self.request("GET", path, on_done, timeout_ms=timeout_ms)

    def send(self, path, payload, on_done=None, method="POST", timeout_ms=DEFAULT_TIMEOUT_MS):
        self.request(method, path, on_done, payload=payload, timeout_ms=timeout_ms)

    def abort_all(self):
        """小窓を閉じる：送っている途中のものをすべて取りやめる（返事の関数は呼ばない）"""
        self._closed = True
        for reply in list(self._pending):
            reply.abort()
        self._pending.clear()

    # ---- 設定 ----
    def load_prefs(self, on_done: Callable[[dict], None]):
        """保存してある設定（取れなければ {}）"""
        self.get("/api/settings", lambda r: on_done(r.data if r.ok and isinstance(r.data, dict) else {}))

    def save_prefs(self, values: dict):
        def done(r):
            if not r.ok:
                log.warning("設定を保存できませんでした（%s）: %s", r.status, list(values))
        self.send("/api/settings", values, done, method="PUT")

    # ---- タスクの一覧 ----
    def load_tasks(self, on_done: Callable[[dict, bool], None]):
        """今日の必須（未完了）・ルーレット項目・今日の習慣と週単位。on_done(一覧, 本体が応答したか)。
        片方の取得に失敗しても、もう片方は出す"""
        got = {}

        def part(key):
            def done(r):
                got[key] = r.data if r.ok else None
                if len(got) == 2:
                    on_done(collect_tasks(got["today"], got["assignments"]), True)
            return done

        def health(r):
            if not r.ok:
                on_done({}, False)
                return
            self.get("/api/todo/today", part("today"))
            self.get("/api/assignments", part("assignments"))

        self.get("/api/health", health)

    # ---- 記録 ----
    def record(self, payload: dict, on_done: Callable[[Reply], None]):
        """POST /api/logs（payload は session.record_payload で作る。終えた時刻 end_at つき）"""
        self.send("/api/logs", payload, on_done, timeout_ms=RECORD_TIMEOUT_MS)

    # ---- 生存通知（順番を守る：前の ping の返事が来るまで次は送らず、最新の中身で1回だけ送り直す） ----
    def ping(self, make_payload: Callable[[], dict], on_done: Callable[[Reply], None]):
        if self._ping_busy:
            self._ping_again = (make_payload, on_done)
            return
        self._ping_busy = True

        def done(r):
            self._ping_busy = False
            again, self._ping_again = self._ping_again, None
            on_done(r)
            if again is not None:
                self.ping(*again)

        self.send("/api/widget/ping", make_payload(), done, timeout_ms=PING_TIMEOUT_MS)

    # ---- 状態の即時の知らせ（開始・終了・記録の直後。DB を使わない軽い受け口 /api/widget/state） ----
    def push_state(self, make_payload: Callable[[], dict]):
        """ping（20秒ごと・計測の確認で本体の DB を使う）の返事を待たずに、状態だけをすぐ送る。
        送っている途中なら、返事のあとで最新の中身を1回だけ送る（本体は sent_at で古い状態を捨てる）"""
        if self._state_busy:
            self._state_again = make_payload
            return
        self._state_busy = True

        def done(_r):
            self._state_busy = False
            again, self._state_again = self._state_again, None
            if again is not None:
                self.push_state(again)

        self.send("/api/widget/state", make_payload(), done, timeout_ms=PING_TIMEOUT_MS)


class CommandPoller:
    """GET /api/widget/command?ack=番号 を問い合わせる（前の問い合わせが終わるまで次は送らない）。返事は on_reply(dict / None)。
    ack は最後に受け取った指示の番号：本体はそれを見るまで同じ指示を渡し続ける（返事が時間切れで届かなくても失わない）"""

    def __init__(self, client: BackendClient, on_reply, ack: Callable[[], int] = lambda: 0):
        self._client = client
        self._busy = False
        self._on_reply = on_reply
        self._ack = ack

    def poll(self):
        if self._busy:
            return
        self._busy = True
        self._client.get(f"/api/widget/command?ack={int(self._ack() or 0)}", self._finished,
                         timeout_ms=COMMAND_TIMEOUT_MS)

    def _finished(self, r: Reply):
        self._busy = False
        self._on_reply(r.data if r.ok and isinstance(r.data, dict) else None)


# ---- 閉じるときだけ：返事を待つ（短い待ち時間） ----
def send_blocking(path, payload):
    """閉じるときの最後の送信。Reply を返す（つながらない・時間切れは status 0）"""
    try:
        return Reply(True, 200, appctl.api_post(path, payload, timeout=CLOSE_TIMEOUT_SEC))
    except appctl.ApiError as e:
        log.warning("本体が %s に %d を返しました: %s", path, e.status, e.detail)
        return Reply(False, e.status, None)
    except (OSError, ValueError) as e:
        log.warning("%s を送れませんでした: %s", path, e)
        return Reply(False, 0, None)
