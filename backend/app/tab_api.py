"""アプリのタブ（ブラウザの画面）が開いているかを本体が覚えておく受け口（2026-11-19。2026-12-04 再起動をまたぐ・番号を見る）。

起動役（launcher.py）は、ブラウザでアプリを開く前に GET /api/tab/status を見て、
アプリのタブがもう開いていれば新しいタブを開かない（PC の起動のときにタブが2枚になり、
古い方が使えなくなっていたため）。代わりに POST /api/tab/refresh で「最新にして」と頼み、
タブは次に本人がそのタブに戻ったときに読み直す（frontend/src/lib/tabGuard.js）。

- タブは開いている間（使っているタブも待機中のタブも）20秒ごとと、見えるようになったときに POST /api/tab/ping を送る。
  本文の port はそのタブの画面（Vite）の番号。画面の番号が変わったら（5173 → 5174 など）古いタブではつながらないので、
  起動役は今の番号のタブだけを数える（appctl.app_tab_open）。
  裏にあるタブはブラウザが間引くので、1分に1回ほどになることもある（判断する側は2分半まで待つ：appctl.TAB_ALIVE_SEC）
- 覚えるのはメモリと、再起動をまたぐための時刻のファイル（backend/data/tab_seen.json：最後の知らせの時刻と番号だけ。
  SAVE_EVERY_SEC ごと・番号が変わったときに書く）。本体を起動し直した直後は、前の本体が受けた知らせの時刻を返す（before_start）
- スマホ・iPad（Tailscale 経由）からの ping は数えない（remote_access：REMOTE_WRITE_PATHS に無いので本体の入口が断り、
  ここでも require_local で確かめる）。PC のタブだけを数える
- 制限には関係しない（ここを偽っても、起動のときにブラウザが開かないだけ）
"""
import json
import logging
import math
import os
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import clock, config, remote_access

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tab")

SEEN_FILE_NAME = "tab_seen.json"
SAVE_EVERY_SEC = 60   # 時刻のファイルを書く間隔（20秒ごとの知らせのたびには書かない）
FUTURE_SLACK_SEC = 5  # 時刻のファイルの時刻が今よりこれ以上先なら使わない

_lock = threading.Lock()
_state = {"started": time.monotonic(), "last_ping": None, "port": None, "saved_wall": 0.0, "refresh": 0}


class PingBody(BaseModel):
    port: int | None = Field(default=None, ge=1, le=65535)   # そのタブの画面の番号（前の版のタブは送らない）


def reset_memory() -> None:
    """テスト用：覚えていることを空にする（ファイルは消さない）"""
    with _lock:
        _state.update(started=time.monotonic(), last_ping=None, port=None, saved_wall=0.0, refresh=0)


def _seen_file() -> Path:
    return Path(config.DATA_DIR) / SEEN_FILE_NAME


def _save_seen(wall: float, port: int | None) -> None:
    """最後の知らせの時刻と番号を書く（途中で落ちても壊れたファイルを残さない。書けなくても知らせは受ける）"""
    path = _seen_file()
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"wall": wall, "port": port}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        logger.warning("タブの知らせの時刻を書けません（%s）", path, exc_info=True)


def _load_seen() -> dict | None:
    try:
        data = json.loads(_seen_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    wall = data.get("wall") if isinstance(data, dict) else None
    # 数でない・有限でない・今より先（時計が戻った・書き換えられた）の時刻は使わない
    if (not isinstance(wall, (int, float)) or isinstance(wall, bool) or not math.isfinite(wall)
            or wall > clock.timestamp() + FUTURE_SLACK_SEC):
        return None
    port = data.get("port")
    return {"wall": float(wall), "port": port if isinstance(port, int) and not isinstance(port, bool) else None}


@router.post("/ping")
def tab_ping(request: Request, body: PingBody | None = None):
    """タブが開いている知らせ。返事の refresh が前と変わっていたら、タブは次に戻ったときに読み直す"""
    remote_access.require_local(request)
    port = body.port if body else None
    wall = clock.timestamp()
    with _lock:
        save = port != _state["port"] or wall - float(_state["saved_wall"]) >= SAVE_EVERY_SEC
        _state["last_ping"] = time.monotonic()
        _state["port"] = port
        if save:
            _state["saved_wall"] = wall
        refresh = _state["refresh"]
    if save:
        _save_seen(wall, port)
    return {"refresh": refresh}


@router.get("/status")
def tab_status():
    """起動役が見る：最後の知らせから何秒たったか（無ければ null）・そのタブの画面の番号（分からなければ null）・
    本体が起動してから何秒か。この本体がまだ知らせを受けていなければ、前の本体が受けた知らせ（before_start：true。
    seen_wall＝その UNIX 秒。起動役が PC の起動より後かを見る）"""
    now = time.monotonic()
    with _lock:
        last, port, started = _state["last_ping"], _state["port"], _state["started"]
    out = {"age_sec": None, "port": None, "before_start": False, "seen_wall": None,
           "uptime_sec": round(now - started, 1)}
    if last is not None:
        out.update(age_sec=round(now - last, 1), port=port)
        return out
    seen = _load_seen()
    if seen is not None:
        out.update(age_sec=round(max(0.0, clock.timestamp() - seen["wall"]), 1), port=seen["port"],
                   before_start=True, seen_wall=seen["wall"])
    return out


@router.post("/refresh")
def tab_refresh():
    """起動役が「ブラウザを開く代わりに、開いているタブを最新にして」と頼む"""
    with _lock:
        _state["refresh"] += 1
        return {"refresh": _state["refresh"]}
