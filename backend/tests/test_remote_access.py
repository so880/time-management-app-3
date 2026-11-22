"""スマホ・iPad から Tailscale 経由で使うときの許可のテスト（remote_access・remote_api。2026-11-08）。

- PC の中からの要求は今までどおり
- 遠く（Tailscale の見出し・PC の外のホスト名）からは：オフなら 403、本人の見出しが無い／違うアカウント／違う名前／Funnel なら 403
- 許可したアカウントなら、読むこと（秘密・内部用を除く）と、決めた操作（タイマー・ルーレット・起床／就寝）だけ
- 遠くからは設定・秘密を書き換えられない・読めない。習慣のタイマーは遠くから始められない
- 書き込みの Origin は設定した https://<名前>.ts.net だけ受け付ける
"""
import pytest
from fastapi.testclient import TestClient

from app import clock, config, crud, main, models, remote_access, remote_api, widget_api
from app.database import get_db
from app.services import gate

HOST = "desktop-abc.tail1234.ts.net"
LOGIN = "owner@example.com"
ON = {"enabled": True, "host": HOST, "login": LOGIN}


@pytest.fixture()
def cfg(monkeypatch):
    """remote_access が読む設定（DB を読まずにこの dict を使う）"""
    box = dict(ON)
    monkeypatch.setattr(remote_access, "_read_config", lambda: dict(box))
    monkeypatch.setattr(config.appctl(), "tailscale_exe", lambda: None)   # テストの PC の tailscale を動かさない
    remote_access.forget_config()
    yield box
    remote_access.forget_config()


@pytest.fixture()
def client(db, cfg):
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app, base_url=f"https://{HOST}")
    main.app.dependency_overrides.clear()


@pytest.fixture()
def local(db, cfg):
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app, base_url="http://127.0.0.1")
    main.app.dependency_overrides.clear()


def me(login=LOGIN, **extra):
    return {"Tailscale-User-Login": login, "Tailscale-User-Name": "Owner", "X-Forwarded-For": "100.64.0.2", **extra}


def _set(cfg, **kw):
    cfg.update(kw)
    remote_access.forget_config()


# ---------- 見分け方（純粋な関数） ----------
def test_is_remote():
    assert remote_access.is_remote("127.0.0.1:8000", {}) is False
    assert remote_access.is_remote("localhost:5173", {}) is False
    assert remote_access.is_remote(HOST, {}) is True
    assert remote_access.is_remote("127.0.0.1:8000", {"tailscale-user-login": LOGIN}) is True
    assert remote_access.is_remote("127.0.0.1:8000", {"x-forwarded-for": "100.64.0.2"}) is True
    assert remote_access.is_remote("127.0.0.1:8000", {"origin": f"https://{HOST}"}) is True
    assert remote_access.is_remote("127.0.0.1:8000", {"origin": "http://localhost:5173"}) is False


def test_normalize_host():
    assert remote_access.normalize_host(f" https://{HOST.upper()}./ ") == HOST


# ---------- PC の中からはいつもどおり ----------
def test_local_unchanged_even_when_remote_off(local, cfg):
    _set(cfg, enabled=False)
    assert local.get("/api/health").status_code == 200
    assert local.post("/api/widget/bye").status_code == 200
    assert local.get("/api/remote/info").json()["remote"] is False


# ---------- 遠くからの接続の条件 ----------
def test_remote_off_is_403(client, cfg):
    _set(cfg, enabled=False)
    assert client.get("/api/health", headers=me()).status_code == 403


def test_remote_without_identity_is_403(client):
    r = client.get("/api/health")
    assert r.status_code == 403
    # 宛先を 127.0.0.1 に書き換える中継でも、中継の見出しがあれば本人の見出しを求める
    local = TestClient(main.app, base_url="http://127.0.0.1")
    assert local.get("/api/health", headers={"X-Forwarded-For": "100.64.0.9"}).status_code == 403


def test_remote_wrong_login_is_403(client):
    assert client.get("/api/health", headers=me("someone@else.com")).status_code == 403
    assert client.get("/api/health", headers=me("")).status_code == 403


def test_remote_allowed_login_ok_case_insensitive(client):
    assert client.get("/api/health", headers=me(LOGIN.upper())).status_code == 200
    r = client.get("/api/remote/info", headers=me())
    assert r.json() == {"remote": True, "login": LOGIN}


def test_remote_other_tailnet_name_is_403(db, cfg):
    main.app.dependency_overrides[get_db] = lambda: db
    try:
        other = TestClient(main.app, base_url="https://other-pc.tail1234.ts.net")
        assert other.get("/api/health", headers=me()).status_code == 403
        assert TestClient(main.app, base_url="https://evil.example").get("/api/health", headers=me()).status_code == 400
    finally:
        main.app.dependency_overrides.clear()


def test_funnel_is_403(client):
    assert client.get("/api/health", headers=me(**{"Tailscale-Funnel-Request": "?1"})).status_code == 403


def test_no_allowed_login_configured_is_403(client, cfg):
    _set(cfg, login="")
    assert client.get("/api/health", headers=me()).status_code == 403


# ---------- 遠くからできること・できないこと ----------
def test_remote_cannot_write_settings_or_protected(client, db):
    for key, value in (("money_api_key", "x"), ("gate_today", {}), ("remote_allowed_login", "evil@x"),
                       ("ui_theme", "light")):
        r = client.put("/api/settings", json={key: value}, headers=me())
        assert r.status_code == 403, key
    assert client.put("/api/remote/config", json={"enabled": True, "host": HOST, "allowed_login": "evil@x"},
                      headers=me()).status_code == 403
    for path in ("/api/gate/emergency_unlock", "/api/todo/check", "/api/widget/start", "/api/roulette/choose",
                 "/api/gate/exemption_request", "/api/reset", "/api/widget/show"):
        assert client.post(path, json={}, headers=me()).status_code == 403, path


def test_remote_settings_read_hides_private_values(client, db):
    crud.set_setting(db, "gas_url", "https://script.google.com/macros/s/secret/exec")
    crud.set_setting(db, "mail_user", "me@example.com")
    crud.set_setting(db, "money_api_key", "AIza-secret")
    crud.set_setting(db, "remote_allowed_login", LOGIN)
    crud.set_setting(db, "ui_theme", "dark")
    db.commit()
    out = client.get("/api/settings", headers=me()).json()
    assert out["gas_url"] == "" and out["mail_user"] == "" and out["money_api_key"] == ""
    assert out["remote_allowed_login"] == ""
    assert out["ui_theme"] == "dark"


def test_remote_blocked_reads(client):
    for path in ("/api/widget/command", "/api/money/backup/export", "/webcam/x.jpg", "/api/webcam/days"):
        assert client.get(path, headers=me()).status_code == 403, path


def test_settings_api_cannot_write_remote_keys_locally(local):
    r = local.put("/api/settings", json={"remote_enabled": True})
    assert r.status_code == 423


# ---------- 書き込みの Origin ----------
def test_csrf_accepts_configured_tailnet_origin_only(client, monkeypatch):
    monkeypatch.setattr(widget_api, "widget_show", lambda: {"ok": True, "already": True})
    ok = client.post("/api/remote/wake", json={"time": "06:10"}, headers=me(Origin=f"https://{HOST}"))
    assert ok.status_code == 200
    for bad in (f"http://{HOST}", "https://other-pc.tail1234.ts.net", "https://evil.example", f"https://{HOST}:8443"):
        r = client.post("/api/remote/wake", json={}, headers=me(Origin=bad))
        assert r.status_code == 403, bad


def test_csrf_tailnet_origin_rejected_when_remote_off(local, cfg):
    _set(cfg, enabled=False)
    assert local.post("/api/widget/bye", headers={"Origin": f"https://{HOST}"}).status_code == 403


# ---------- タイマー ----------
@pytest.fixture()
def habit_db(db, today):
    gate.ensure_gate_defaults(db)
    db.add(models.TodoItem(kind="habit", title="英語", weekdays=str(clock.today().weekday()), start="10:00",
                           end="11:00", enabled=True, created=""))
    db.commit()
    return db


def test_remote_cannot_start_gate_habit(client, habit_db, monkeypatch):
    monkeypatch.setattr(widget_api, "widget_show", lambda: {"ok": True, "already": True})
    r = client.post("/api/remote/start", json={"task": "英語"}, headers=me())
    assert r.status_code == 423
    r = client.post("/api/remote/start", json={"task": "📱 英語"}, headers=me())
    assert r.status_code == 423
    assert widget_api.widget.take_command() == {}


def test_remote_can_start_and_stop_other_task(client, habit_db, monkeypatch):
    monkeypatch.setattr(widget_api, "widget_show", lambda: {"ok": True, "already": True})
    r = client.post("/api/remote/start", json={"task": "ジム"}, headers=me())
    assert r.status_code == 200
    assert widget_api.widget.take_command() == {"start": "ジム"}
    # 止める（小窓が計測していないときは 409。通ること自体＝許可の確認）
    assert client.post("/api/widget/stop", headers=me()).status_code == 409


def test_quick_tasks_exclude_gate_habits(habit_db, today):
    crud.set_setting(habit_db, remote_api.QUICK_TASKS_KEY, ["ジム", "英語"])
    habit_db.commit()
    assert remote_api._quick_tasks(habit_db, today) == ["ジム"]


# ---------- 起床・就寝 ----------
def test_wake_sleep_log(client, db, today, monkeypatch):
    assert client.post("/api/remote/wake", json={"time": "05:02"}, headers=me()).json()["date"] == today
    assert client.post("/api/remote/sleep", json={"time": "21:40"}, headers=me()).json()["date"] == today
    log = crud.get_setting(db, remote_api.SLEEP_LOG_KEY)
    assert log[today] == {"wake": "05:02", "sleep": "21:40"}
    r = client.post("/api/remote/sleep", json={"time": "00:30"}, headers=me())
    assert r.json()["date"] == clock.shift_day(today, -1)
    assert client.post("/api/remote/wake", json={"time": "25:00"}, headers=me()).status_code == 422


def test_summary_shape(client, habit_db):
    r = client.get("/api/remote/summary", headers=me())
    assert r.status_code == 200
    d = r.json()
    assert {"date", "gate", "must", "habits", "due", "schedule", "sleep", "quick"} <= set(d)
    assert d["habits"][0]["title"] == "英語"
    assert "英語" not in d["quick"]


# ---------- 設定（PC の中から） ----------
def test_config_locked_while_restricted_but_off_always_ok(local, habit_db, monkeypatch):
    remote_access.forget_config()
    body = {"enabled": True, "host": HOST, "allowed_login": LOGIN}
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": False, "game_base": False})
    assert local.put("/api/remote/config", json=body).status_code == 423
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": True, "game_base": True})
    r = local.put("/api/remote/config", json=body)
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["url"] == f"https://{HOST}/"
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": False, "game_base": False})
    assert local.put("/api/remote/config", json=dict(body, enabled=False)).status_code == 200
    assert crud.get_setting(habit_db, "remote_enabled") is False
    # 名前の形が違う・オンなのにアカウントが空
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": True, "game_base": True})
    assert local.put("/api/remote/config", json=dict(body, host="example.com")).status_code == 422
    assert local.put("/api/remote/config", json=dict(body, allowed_login="")).status_code == 422


# ---------- PC 側の Tailscale の部品（appctl） ----------
def test_serve_args_tailnet_only():
    ctl = config.appctl()
    assert ctl.serve_args(5174) == ["serve", "--bg", "--https=443", "http://127.0.0.1:5174"]
    assert ctl.serve_off_args() == ["serve", "--https=443", "off"]
    assert not any("funnel" in a for a in ctl.serve_args(5173))


def test_tailscale_self_parses_status(monkeypatch):
    import subprocess
    ctl = config.appctl()
    out = ('{"Self": {"DNSName": "Desktop-ABC.tail1234.ts.net.", "UserID": 42},'
           ' "User": {"42": {"LoginName": "owner@example.com"}}}')
    monkeypatch.setattr(ctl, "tailscale_run",
                        lambda args, timeout=20: subprocess.CompletedProcess(args, 0, out, ""))
    assert ctl.tailscale_self() == {"host": "desktop-abc.tail1234.ts.net", "login": "owner@example.com"}
    monkeypatch.setattr(ctl, "tailscale_run", lambda args, timeout=20: None)
    assert ctl.tailscale_self() == {"host": "", "login": ""}
