"""アプリのタブが開いているかの受け口（tab_api）：タブの知らせ・起動役が見る状態・「最新にして」の頼み"""
import pytest
from fastapi.testclient import TestClient

from app import main, tab_api


@pytest.fixture()
def client():
    tab_api.reset_memory()
    yield TestClient(main.app, base_url="http://localhost")
    tab_api.reset_memory()


def test_status_before_and_after_ping(client):
    st = client.get("/api/tab/status").json()
    assert st["age_sec"] is None and st["uptime_sec"] >= 0
    assert client.post("/api/tab/ping").json() == {"refresh": 0}
    assert 0 <= client.get("/api/tab/status").json()["age_sec"] < 5


def test_refresh_changes_number_seen_by_ping(client):
    assert client.post("/api/tab/ping").json()["refresh"] == 0
    assert client.post("/api/tab/refresh").json()["refresh"] == 1
    assert client.post("/api/tab/ping").json()["refresh"] == 1


def test_other_site_cannot_ping(client):
    r = client.post("/api/tab/ping", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_phone_ping_is_refused(client):
    """スマホ・iPad（Tailscale 経由）のタブは数えない（遠くから書ける受け口に入れていない）"""
    from app import remote_access
    assert "/api/tab/ping" not in remote_access.REMOTE_WRITE_PATHS
    assert "/api/tab/refresh" not in remote_access.REMOTE_WRITE_PATHS
