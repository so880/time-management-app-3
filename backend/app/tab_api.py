"""アプリのタブ（ブラウザの画面）が開いているかを本体が覚えておく受け口（2026-11-19）。

起動役（launcher.py）は、ブラウザでアプリを開く前に GET /api/tab/status を見て、
アプリのタブがもう開いていれば新しいタブを開かない（PC の起動のときにタブが2枚になり、
古い方が使えなくなっていたため）。代わりに POST /api/tab/refresh で「最新にして」と頼み、
タブは次に本人がそのタブに戻ったときに読み直す（frontend/src/lib/tabGuard.js）。

- タブは開いている間（使っているタブも待機中のタブも）20秒ごとに POST /api/tab/ping を送る。
  裏にあるタブはブラウザが間引くので、1分に1回ほどになることもある（判断する側は2分半まで待つ：appctl.TAB_ALIVE_SEC）
- 覚えるのはメモリだけ（本体を起動し直すと消える。そのときは起動役が少し待ってから判断する：uptime_sec）
- スマホ・iPad（Tailscale 経由）からの ping は remote_access が断る（REMOTE_WRITE_PATHS に無い）。PC のタブだけを数える
- 制限には関係しない（ここを偽っても、起動のときにブラウザが開かないだけ）
"""
import threading
import time

from fastapi import APIRouter

router = APIRouter(prefix="/api/tab")

_lock = threading.Lock()
_state = {"started": time.monotonic(), "last_ping": None, "refresh": 0}


def reset_memory() -> None:
    """テスト用：覚えていることを空にする"""
    with _lock:
        _state.update(started=time.monotonic(), last_ping=None, refresh=0)


@router.post("/ping")
def tab_ping():
    """タブが開いている知らせ。返事の refresh が前と変わっていたら、タブは次に戻ったときに読み直す"""
    with _lock:
        _state["last_ping"] = time.monotonic()
        return {"refresh": _state["refresh"]}


@router.get("/status")
def tab_status():
    """起動役が見る：最後の知らせから何秒たったか（まだ無ければ null）と、本体が起動してから何秒か"""
    now = time.monotonic()
    with _lock:
        last = _state["last_ping"]
        return {"age_sec": None if last is None else round(now - last, 1),
                "uptime_sec": round(now - _state["started"], 1)}


@router.post("/refresh")
def tab_refresh():
    """起動役が「ブラウザを開く代わりに、開いているタブを最新にして」と頼む"""
    with _lock:
        _state["refresh"] += 1
        return {"refresh": _state["refresh"]}
