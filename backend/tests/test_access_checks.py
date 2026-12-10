"""PC の中からだけ・ワーカーの合言葉の確かめ（在席・勉強ではない状態・自動のタイマー・スマホの設定の受け口）。

それぞれの受け口が、遠く（スマホ・Tailscale）からの要求を 403 で断ること、ワーカーの受け口は合言葉が無い・違うと
403 で断ることを、返す文も含めて確かめる。遠くの見分けそのもの（remote_access.is_remote）は test_remote_access が確かめる。
ここでは受け口の確かめだけを見るため、remote_access.request_is_remote を「遠く」に差し替える（入口の remote_guard は通る）。
"""
import pytest

from app import remote_access

from .conftest import WORKER_HEADERS

LOCAL_ONLY = "PC の中からだけ使えます（スマホからは使えません）"
LOCAL_ONLY_ANSWER = "PC の中からだけ使えます（スマホからは答えられません）"
REMOTE_CONFIG = "スマホからはこの設定を変えられません（PC で操作してください）"
BAD_SECRET = "ワーカーの合言葉が違います"

# (方法, パス, 本文)：本文は入力の確かめ（422）を通る最小のもの
WORKER_ENDPOINTS = [
    ("GET", "/api/activity/wanted", None),
    ("POST", "/api/activity/samples", {}),
    ("POST", "/api/autotimer/pc", {}),
    ("POST", "/api/presence/camera_result", {"ok": True}),
    ("POST", "/api/presence/ping", {}),
    ("GET", "/api/presence/preview/wanted", None),
    ("POST", "/api/presence/preview/frame", {}),
]
LOCAL_ENDPOINTS = [
    ("POST", "/api/activity/eval", {}),
    ("POST", "/api/activity/suggest", {}),
    ("POST", "/api/activity/thresholds/apply", {}),
    ("POST", "/api/activity/stage", {"stage": "eval"}),
    ("POST", "/api/activity/answer", {"id": "x", "answer": "yes"}),
    ("POST", "/api/autotimer/answer", {"id": "x", "choice": "study"}),
    ("PUT", "/api/autotimer/config", {"enabled": False}),
    ("POST", "/api/presence/config", {}),
    ("POST", "/api/presence/thresholds", {}),
    ("POST", "/api/presence/camera_test", {}),
    ("PUT", "/api/presence/habit_options", {"title": "x"}),
    ("POST", "/api/presence/preview/start", {}),
    ("POST", "/api/presence/preview/stop", {}),
    ("GET", "/api/presence/preview/state", None),
    ("GET", "/api/presence/preview/frame.jpg", None),
    ("POST", "/api/presence/calibration/start", {}),
    ("POST", "/api/presence/calibration/stop", {}),
    ("POST", "/api/presence/calibration/finish", {}),
    ("POST", "/api/presence/enforce/stop", {}),
    ("PUT", "/api/remote/config", {}),
]
# 遠くから来たときの文（自動のタイマーとスマホの設定だけ文が違う）
REMOTE_DETAIL = {"/api/autotimer/pc": LOCAL_ONLY_ANSWER, "/api/autotimer/answer": LOCAL_ONLY_ANSWER,
                 "/api/autotimer/config": LOCAL_ONLY_ANSWER, "/api/remote/config": REMOTE_CONFIG}


def _send(client, method, path, body, headers=None):
    kw = {} if body is None else {"json": body}
    return client.request(method, path, headers=headers or {}, **kw)


@pytest.mark.parametrize("method,path,body", WORKER_ENDPOINTS + LOCAL_ENDPOINTS)
def test_remote_is_refused_even_with_worker_secret(client, monkeypatch, method, path, body):
    monkeypatch.setattr(remote_access, "request_is_remote", lambda request: True)
    r = _send(client, method, path, body, WORKER_HEADERS)
    assert r.status_code == 403
    assert r.json()["detail"] == REMOTE_DETAIL.get(path, LOCAL_ONLY)


@pytest.mark.parametrize("method,path,body", WORKER_ENDPOINTS)
@pytest.mark.parametrize("headers", [None, {"X-FC-Worker-Secret": "x"}, {"X-FC-Worker-Secret": ""}])
def test_worker_endpoints_need_the_secret(client, method, path, body, headers):
    r = _send(client, method, path, body, headers)
    assert r.status_code == 403
    assert r.json()["detail"] == BAD_SECRET


@pytest.mark.parametrize("method,path,body", WORKER_ENDPOINTS)
def test_worker_endpoints_pass_with_the_secret(client, method, path, body):
    assert _send(client, method, path, body, WORKER_HEADERS).status_code != 403
