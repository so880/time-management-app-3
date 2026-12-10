"""📷 ワーカー（webcam_worker）の合言葉（2026-11-10 依頼者の承認）。

本体は起動のたびに新しい合言葉を作り、backend/data/worker_secret.txt（appctl.WORKER_SECRET_FILE）に書く。
ワーカーはそれを読んで、在席のサンプル（POST /api/presence/ping）・カメラの確認の結果・
カメラの映り方の画像を送るときに見出し X-FC-Worker-Secret に付ける。本体は合言葉が合わない要求を 403 で断る。

防げること：画面・ブラウザの他のページ・スマホ（Tailscale）・合言葉を知らないツールから、偽の「席にいた」を送ること。
防げないこと（正直な限界。docs/SECURITY.md）：このファイルは普段のユーザーが読めるので、本人が読んで自分で送れば偽装できる。
"""
import hmac
import logging
import secrets
import threading

from fastapi import HTTPException

from . import config, remote_access

logger = logging.getLogger(__name__)

HEADER = config.appctl().WORKER_SECRET_HEADER
_lock = threading.Lock()
_state = {"value": "", "path": None}


def secret_file():
    return _state["path"] or config.appctl().WORKER_SECRET_FILE


def ensure_new() -> str:
    """新しい合言葉を作ってファイルに書く（本体の起動時に1回）。書けなくてもメモリの値で確かめる（ワーカーは送れない＝数えない側）"""
    value = secrets.token_urlsafe(32)
    with _lock:
        _state["value"] = value
    path = secret_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(value, encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logger.exception("ワーカーの合言葉を書けません（在席のサンプルを受け取れません）: %s", path)
    return value


def check(value: str | None) -> bool:
    """届いた合言葉が今の合言葉と同じか（まだ作っていなければ常に False）"""
    with _lock:
        cur = _state["value"]
    if not cur or not value:
        return False
    return hmac.compare_digest(str(value).encode("utf-8"), cur.encode("utf-8"))


def require_worker(request, local_detail: str = remote_access.LOCAL_ONLY_DETAIL) -> None:
    """ワーカー（webcam_worker・pc_tracker）からの要求だけ（PC の中から、かつ合言葉が合うもの。違えば 403）"""
    remote_access.require_local(request, local_detail)
    if not check(request.headers.get(HEADER)):
        raise HTTPException(status_code=403, detail="ワーカーの合言葉が違います")
