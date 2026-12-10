"""アプリのタブが開いているかの受け口（tab_api）：タブの知らせ・起動役が見る状態・「最新にして」の頼み"""
import pytest
from fastapi.testclient import TestClient

from app import config, main, tab_api


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)   # 時刻のファイル（tab_seen.json）は一時フォルダへ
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


def test_ping_remembers_port_and_survives_restart(client, at_time):
    """2026-12-04：知らせの画面の番号を覚える。本体を起動し直しても、前の本体が受けた知らせの時刻と番号を返す"""
    from datetime import datetime, timedelta
    t0 = datetime(2026, 12, 4, 19, 0)
    at_time(t0)
    assert client.post("/api/tab/ping", json={"port": 5173}).json() == {"refresh": 0}
    st = client.get("/api/tab/status").json()
    assert st["port"] == 5173 and st["before_start"] is False and st["age_sec"] < 5
    tab_api.reset_memory()                         # 本体を起動し直した（メモリは空）
    at_time(t0 + timedelta(seconds=30))
    st = client.get("/api/tab/status").json()
    assert st["before_start"] is True and st["port"] == 5173 and st["age_sec"] == 30
    assert st["seen_wall"] == t0.timestamp()
    client.post("/api/tab/ping")                   # 前の版のタブ（番号を送らない）も受ける
    st = client.get("/api/tab/status").json()
    assert st["before_start"] is False and st["port"] is None


def test_seen_file_is_not_written_on_every_ping(client, at_time):
    from datetime import datetime, timedelta
    t0 = datetime(2026, 12, 4, 19, 0)
    at_time(t0)
    client.post("/api/tab/ping", json={"port": 5173})
    f = config.DATA_DIR / tab_api.SEEN_FILE_NAME
    first = f.read_text(encoding="utf-8")
    at_time(t0 + timedelta(seconds=20))
    client.post("/api/tab/ping", json={"port": 5173})
    assert f.read_text(encoding="utf-8") == first             # 20秒では書かない
    at_time(t0 + timedelta(seconds=25))
    client.post("/api/tab/ping", json={"port": 5174})         # 番号が変わったらすぐ書く
    assert '"port": 5174' in f.read_text(encoding="utf-8")


def test_phone_ping_is_not_counted(client):
    """Tailscale のスマホからの知らせ（遠くの見出し付き）は断り、タブとして数えない"""
    r = client.post("/api/tab/ping", json={"port": 5173}, headers={"Tailscale-User-Login": "someone@example.com"})
    assert r.status_code == 403
    assert client.get("/api/tab/status").json()["age_sec"] is None


@pytest.mark.parametrize("wall", ["NaN", "Infinity", 10 ** 12, "\"abc\"", "true"])
def test_bad_or_future_seen_time_is_ignored(client, at_time, wall):
    """時刻のファイルの時刻が有限でない・今より先・数でないときは使わない（前の本体の知らせは無いものとする）"""
    from datetime import datetime
    at_time(datetime(2026, 12, 4, 19, 0))
    (config.DATA_DIR / tab_api.SEEN_FILE_NAME).write_text('{"wall": %s, "port": 5173}' % wall, encoding="utf-8")
    st = client.get("/api/tab/status").json()
    assert st["age_sec"] is None and st["before_start"] is False
