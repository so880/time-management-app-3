"""小窓の ping / start の受け口（widget_api・schemas.WidgetPing / WidgetStart）が、小窓・画面が送る形のまま受け付けるか。
計測中（running=True）は DB に記録するので、DB に触れない形に差し替えて確かめる。
start はタスクが空の場合だけ（タスクがあると小窓を起動してしまうため）。
小窓の状態は widget_api.widget（conftest が毎回空にする）"""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import main, schemas, sessions, widget_api

W = widget_api.widget


@pytest.fixture()
def client():
    # lifespan（起動時の処理）は動かさない：with を使わずに作る
    return TestClient(main.app, base_url="http://localhost")


def test_ping_without_body(client):
    r = client.post("/api/widget/ping")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "presence_warn": "", "presence_mode": "", "presence_from": ""}   # 止まっているときは在席の注意なし
    assert W.running is False
    assert W.last_ping > 0


def test_ping_widget_payload_ignores_unknown_keys(client):
    # 小窓（widget/）が計測していないときに送る形
    r = client.post("/api/widget/ping", json={"alive": True, "running": False})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "presence_warn": "", "presence_mode": "", "presence_from": ""}   # 止まっているときは在席の注意なし


def test_ping_clamps_elapsed(client):
    client.post("/api/widget/ping", json={"running": False, "task": "x", "elapsed_sec": -5})
    assert W.elapsed_sec == 0
    client.post("/api/widget/ping", json={"running": False, "elapsed_sec": 10 ** 9})
    assert W.elapsed_sec == sessions.MAX_LOG_MINUTES * 60


def test_ping_does_not_carry_commands(client):
    """指示の渡り道は /api/widget/command だけ（ping の返事では渡さない・消さない）"""
    W.set_command(start="SPI")
    r = client.post("/api/widget/ping", json={"alive": True, "running": False})
    assert r.json() == {"ok": True, "presence_warn": "", "presence_mode": "", "presence_from": ""}   # 止まっているときは在席の注意なし
    assert W.take_command() == {"start": "SPI"}


@pytest.mark.parametrize("kwargs", [{}, {"json": {}}, {"json": {"task": "  "}}])
def test_start_requires_task(client, kwargs):
    r = client.post("/api/widget/start", **kwargs)
    assert r.status_code == 422
    assert r.json()["detail"] == "task を指定してください"


# ---- 2026-11-07：アプリ ⇄ 小窓をすぐに・同じ秒で（started_at と /api/widget/command） ----
class _NoDB:
    def __enter__(self):
        return None

    def __exit__(self, *a):
        return False

    def commit(self):
        pass


@pytest.fixture()
def running_client(client, monkeypatch):
    """計測中の ping を DB に触れずに受けられるようにする（区間の記録と習慣の自動完了を外す）"""
    monkeypatch.setattr(widget_api, "SessionLocal", _NoDB)
    monkeypatch.setattr(widget_api.widget_sessions, "observe", lambda db, task: None)
    monkeypatch.setattr(widget_api.widget_sessions, "observed_seconds", lambda db: 0)
    monkeypatch.setattr(widget_api, "_auto_complete_while_running", lambda task, observed: None)
    monkeypatch.setattr(widget_api.gcal_sync, "phone_timer_state",
                        lambda: {"running": False, "task": "", "elapsed_sec": 0})
    return client


def test_status_passes_started_at_from_widget(running_client):
    st = time.time() - 125.4
    running_client.post("/api/widget/ping", json={"alive": True, "running": True, "task": "SPI",
                                                  "elapsed_sec": 125, "started_at": st})
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is True and r["source"] == "widget" and r["task"] == "SPI"
    assert r["started_at"] == pytest.approx(st)
    # 経過秒は floor(今 − started_at)：最後の ping の時点の整数に足すのではない（1秒ずれない）
    assert r["elapsed_sec"] in (125, 126)


def test_status_started_at_fallback_for_old_widget(running_client):
    before = time.time()
    running_client.post("/api/widget/ping", json={"running": True, "task": "x", "elapsed_sec": 60})
    r = running_client.get("/api/widget/status").json()
    assert r["started_at"] == pytest.approx(before - 60, abs=2)
    assert r["elapsed_sec"] in (60, 61)


@pytest.mark.parametrize("bad", [10 ** 12, -1.0, 0])
def test_ping_rejects_unusable_started_at(running_client, bad):
    now = time.time()
    running_client.post("/api/widget/ping", json={"running": True, "task": "x", "elapsed_sec": 30,
                                                  "started_at": bad})
    assert W.started_at == pytest.approx(now - 30, abs=2)


def test_status_right_after_stop(running_client):
    running_client.post("/api/widget/ping", json={"running": True, "task": "SPI", "elapsed_sec": 300,
                                                  "started_at": time.time() - 300})
    assert running_client.get("/api/widget/status").json()["running"] is True
    running_client.post("/api/widget/ping", json={"alive": True, "running": False})
    r = running_client.get("/api/widget/status").json()
    assert {k: r[k] for k in ("alive", "running", "stopping", "task", "elapsed_sec", "started_at", "source")} == {
        "alive": True, "running": False, "stopping": False, "task": "", "elapsed_sec": 0, "started_at": None,
        "source": ""}
    assert isinstance(r["rev"], int)


def test_app_stop_shows_stopped_immediately(running_client):
    """アプリ（またはスマホ）から止めたら、小窓が指示を受け取る前でも status は止まった表示（経過が進み続けない）。
    小窓には指示がそのまま届き、止まった知らせが来たら stopping も消える"""
    running_client.post("/api/widget/ping", json={"running": True, "task": "SPI", "elapsed_sec": 60,
                                                  "started_at": time.time() - 60})
    assert running_client.post("/api/widget/stop").json()["ok"] is True
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is False and r["stopping"] is True and r["elapsed_sec"] == 0 and r["started_at"] is None
    assert widget_api.pc_timer_state()["running"] is False       # スマホにも止まったと見せる
    assert W.measuring() is True                                 # 本当の状態は小窓の知らせまで計測中
    assert running_client.get("/api/widget/command").json() == {"stop": True}
    running_client.post("/api/widget/state", json={"running": False, "sent_at": time.time()})
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is False and r["stopping"] is False and W.stop_requested_at is None


def test_app_stop_of_auto_timer_shows_stopped_immediately(running_client):
    """自動の計測（小窓が auto の番号つきで計測中）をアプリから止めたときも、小窓が指示を受け取る前から
    status は止まった表示（自動の印も消える）。小窓へは自動の計測にも効く ふつうの stop が届く"""
    running_client.post("/api/widget/ping", json={"running": True, "task": "", "auto": "auto-1", "features": ["auto"],
                                                  "elapsed_sec": 600, "started_at": time.time() - 600})
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is True and r["auto"] is True
    assert running_client.post("/api/widget/stop").json()["ok"] is True
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is False and r["stopping"] is True and r["auto"] is False and r["started_at"] is None
    assert running_client.get("/api/widget/command").json() == {"stop": True}
    # 遅れて届いた計測中の ping（止める前に作られたもの）でも、止まった表示は戻らない
    running_client.post("/api/widget/ping", json={"running": True, "auto": "auto-1", "features": ["auto"],
                                                  "elapsed_sec": 601, "started_at": time.time() - 601})
    assert running_client.get("/api/widget/status").json()["running"] is False


def test_stop_request_expires_if_widget_never_stops(running_client, monkeypatch):
    """小窓が指示を受け取らないまま有効期限が過ぎたら、本当の状態（計測中）に戻して見せる（嘘を出し続けない）"""
    running_client.post("/api/widget/ping", json={"running": True, "task": "SPI", "elapsed_sec": 10})
    running_client.post("/api/widget/stop")
    later = time.time() + widget_api.WIDGET_COMMAND_TTL + 1
    W.last_ping = later   # 小窓は生きている
    assert W.shown_running(later) is True and W.stopping(later) is False


def test_new_start_clears_stop_request():
    W.set_command(stop=True)
    W.set_command(start="SPI")
    assert W.stop_requested_at is None


def test_record_rev_changes_after_record():
    n = sessions.record_rev()
    sessions.bump_record_rev()
    assert sessions.record_rev() == n + 1


def test_status_after_bye(running_client):
    running_client.post("/api/widget/ping", json={"running": True, "task": "SPI", "elapsed_sec": 5})
    running_client.post("/api/widget/bye")
    r = running_client.get("/api/widget/status").json()
    assert r["alive"] is False and r["running"] is False and r["started_at"] is None


def test_command_endpoint_is_consumed_once(client):
    client.post("/api/widget/ping", json={"alive": True, "running": False})
    assert client.get("/api/widget/command").json() == {}
    W.set_command(start="SPI")
    assert client.get("/api/widget/command").json() == {"start": "SPI"}
    assert client.get("/api/widget/command").json() == {}
    assert client.post("/api/widget/ping", json={"running": False}).json() == {"ok": True, "presence_warn": "", "presence_mode": "", "presence_from": ""}


def test_stop_command_reaches_running_widget(running_client):
    running_client.post("/api/widget/ping", json={"running": True, "task": "SPI", "elapsed_sec": 10})
    assert running_client.post("/api/widget/stop").json() == {"ok": True, "task": "SPI"}
    assert running_client.get("/api/widget/command").json() == {"stop": True}
    assert running_client.get("/api/widget/command").json() == {}


def test_command_expires(client):
    W.set_command(start="SPI")
    assert W.take_command(now=time.time() + widget_api.WIDGET_COMMAND_TTL + 1) == {}
    assert client.get("/api/widget/command").json() == {}   # 期限切れの指示は消えている


def test_command_consumed_once_under_concurrency():
    W.set_command(start="SPI")
    got = []
    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        got.append(W.take_command())

    ts = [threading.Thread(target=worker) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sum(1 for g in got if g.get("start") == "SPI") == 1


def test_ping_updates_are_consistent_under_concurrency():
    """ping が同時に来ても、状態（計測中・タスク・開始時刻）が混ざらない（WidgetState のロック）"""
    from app import schemas
    barrier = threading.Barrier(8)

    def worker(i):
        barrier.wait()
        for _ in range(50):
            W.update(schemas.WidgetPing(running=True, task=f"t{i}", elapsed_sec=i), time.time())

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    i = int(W.task[1:])
    assert W.elapsed_sec == i and W.started_at == pytest.approx(time.time() - i, abs=3)


def test_phone_timer_started_at_in_status(client, monkeypatch):
    monkeypatch.setattr(widget_api.gcal_sync, "_PHONE_TIMER",
                        {"running": True, "task": "英語", "started_ms": int((time.time() - 90) * 1000),
                         "checked": 0.0})
    r = client.get("/api/widget/status").json()
    assert r["source"] == "phone" and r["running"] is True
    assert r["started_at"] == pytest.approx(time.time() - 90, abs=2)


def test_stale_ping_does_not_overwrite_newer_stop():
    """終了の知らせ（新しい）の後に、計測中の ping（古い）が遅れて届いても、止まった状態のまま"""
    W = widget_api.WidgetState()
    t = time.time()
    assert W.update(schemas.WidgetPing(running=False, sent_at=t + 1), t + 1) is True
    assert W.update(schemas.WidgetPing(running=True, task="英語", elapsed_sec=60, started_at=t - 59, sent_at=t), t + 2) is False
    assert W.running is False and W.alive(t + 2)
    # 新しい状態は使う。時計を大きく戻したときも使う
    assert W.update(schemas.WidgetPing(running=True, task="英語", started_at=t, sent_at=t + 3), t + 3) is True
    assert W.update(schemas.WidgetPing(running=False, sent_at=t - 3600), t + 4) is True and W.running is False
    # sent_at を送らない古い小窓は従来どおり
    assert W.update(schemas.WidgetPing(running=True, task="数学"), t + 5) is True and W.task == "数学"


def test_state_endpoint_is_immediate(monkeypatch, db):
    """POST /api/widget/state は状態をすぐ変える（アプリの表示が次の1秒で変わる）。
    計測の確認（区間の始まり・終わり）は本体の時計で記録する"""
    from sqlalchemy.orm import sessionmaker
    monkeypatch.setattr(widget_api, "SessionLocal", sessionmaker(bind=db.get_bind(), autoflush=False))
    t = time.time()
    widget_api.widget_state(schemas.WidgetPing(running=True, task="英語", started_at=t - 10, sent_at=t))
    st = widget_api.widget_status()
    assert st["running"] is True and st["task"] == "英語"
    widget_api.widget_state(schemas.WidgetPing(running=False, sent_at=t + 1))
    assert widget_api.widget_status()["running"] is False


# ---- 2026-11-09：アプリの「終了して記録」が効かない（指示が届かない・止めたのにまた始まる）を防ぐ ----
def test_stop_command_is_redelivered_until_ack(running_client):
    """問い合わせの返事が小窓に届かなくても（時間切れ）、stop は ack が来るまで同じ番号で渡し続ける"""
    t = time.time()
    running_client.post("/api/widget/state", json={"running": True, "task": "勉強", "started_at": t - 60, "sent_at": t})
    running_client.post("/api/widget/stop")
    first = running_client.get("/api/widget/command", params={"ack": 0}).json()
    assert first["stop"] is True and isinstance(first["id"], int)
    # 1回目の返事は届かなかった：小窓は同じ ack のまま問い合わせ直す
    assert running_client.get("/api/widget/command", params={"ack": 0}).json() == first
    # 受け取った（ack）→ 消える
    assert running_client.get("/api/widget/command", params={"ack": first["id"]}).json() == {}
    assert running_client.get("/api/widget/command", params={"ack": first["id"]}).json() == {}


def test_app_stop_then_stale_running_push_stays_stopped(running_client):
    """開始 → アプリから止める → 小窓の「止まった」→ 遅れて届いた古い「計測中」の順でも、止まったまま・勝手に始まらない"""
    t = time.time()
    running_client.post("/api/widget/state", json={"running": True, "task": "勉強", "started_at": t - 60, "sent_at": t - 1})
    assert running_client.post("/api/widget/stop").json()["ok"] is True
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is False and r["stopping"] is True
    cmd = running_client.get("/api/widget/command", params={"ack": 0}).json()
    assert cmd.get("stop") is True and "start" not in cmd
    running_client.post("/api/widget/state", json={"running": False, "sent_at": t + 1})
    # 止める前に作られた ping（計測中・古い sent_at）が後から届く
    stale = {"running": True, "task": "勉強", "elapsed_sec": 61, "started_at": t - 60, "sent_at": t}
    assert running_client.post("/api/widget/state", json=stale).json()["applied"] is False
    running_client.post("/api/widget/ping", json=stale)
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is False and r["stopping"] is False and r["started_at"] is None
    assert running_client.get("/api/widget/command", params={"ack": cmd["id"]}).json() == {}


def test_stop_drops_pending_start():
    """「開始」を頼んだあとに「止めて」を頼んだら、開始は渡さない（後から頼んだほうだけ）"""
    W.set_command(start="SPI")
    W.set_command(stop=True)
    assert W.take_command(ack=0) == {}   # 小窓は止まっている：stop は渡せない・start は捨てた
    assert W.take_command() == {}


def test_start_not_replayed_after_widget_started(running_client):
    """開始の指示：小窓が始めた知らせ（running）が届いたら、ack の前でも二度は渡さない"""
    running_client.post("/api/widget/ping", json={"alive": True, "running": False})
    W.set_command(start="SPI")
    cmd = running_client.get("/api/widget/command", params={"ack": 0}).json()
    assert cmd["start"] == "SPI"
    t = time.time()
    running_client.post("/api/widget/state", json={"running": True, "task": "SPI", "started_at": t, "sent_at": t})
    assert running_client.get("/api/widget/command", params={"ack": 0}).json() == {}
    running_client.post("/api/widget/state", json={"running": False, "sent_at": t + 1})
    assert running_client.get("/api/widget/command", params={"ack": 0}).json() == {}   # 止めたあとにまた始まらない


def test_status_awaiting_while_widget_picks_record(running_client):
    """小窓で止めて「何をやったか」を選んでいる間は awaiting（アプリは「小窓で記録を選んでください」）"""
    t = time.time()
    running_client.post("/api/widget/state", json={"running": True, "started_at": t - 60, "sent_at": t})
    running_client.post("/api/widget/stop")
    running_client.post("/api/widget/state", json={"running": False, "awaiting": True, "sent_at": t + 1})
    r = running_client.get("/api/widget/status").json()
    assert r["running"] is False and r["awaiting"] is True
    running_client.post("/api/widget/state", json={"running": False, "awaiting": False, "sent_at": t + 2})
    assert running_client.get("/api/widget/status").json()["awaiting"] is False
