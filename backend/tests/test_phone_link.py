"""スマホ（Apps Script）↔ PC のやり取りを速く・確かにする（2026-12-01 第3弾）。

- 停止の合図は番号つき。PC は実行したら次の phone_sync で cmd_ack を返す（Apps Script はそれまで消さない）。
  同じ番号は2回実行しない。合図より後に始めた計測は止めない（PC を再起動して番号を忘れたときの守り）
- 古い Apps Script（proto なし・番号なし）とも動く：合図は1回だけ届くので、そのまま1回実行する。間隔は以前の30秒
- 間隔：新しい Apps Script なら計測中5秒・それ以外15秒。PC の様子が変わったら（開始・停止）すぐ送る
- 止めた結果（計測 ○分／数えた ○分・小窓で項目を選ぶ待ち・答え待ちの自動の計測）を pc_timer の last_stop で送る
- 選択肢は中身が変わったとき・5分ごとだけ送る（Apps Script のプロパティの書き込みを減らす）。古い Apps Script には毎回
"""
import pytest

from app import clock, crud, gcal_sync, http_json, models, sessions

pytestmark = pytest.mark.usefixtures("_reset_sync")


@pytest.fixture()
def _reset_sync():
    gcal_sync.reset_phone_sync()
    yield
    gcal_sync.reset_phone_sync()


class FakeGas:
    """gas_bridge.gs の phone_sync の合図の扱いをまねる（proto=2 が新しい版、0 が古い版）"""

    def __init__(self, proto=2):
        self.proto = proto
        self.cmd = None          # {"id", "at"}
        self.last = None         # {"id", "state"}
        self.sent = []
        self.lose_reply = 0      # 次の n 回は、Apps Script は処理したが返事が PC に届かない
        self.ignore_ack = 0      # 次の n 回は、PC の受け取りの返事が届かない
        self.seq = 0

    def stop(self, at_ms=None):
        if self.cmd is None:
            self.seq += 1
            self.cmd = {"id": f"c{self.seq}", "at": at_ms or int(clock.timestamp() * 1000)}
        return self.cmd["id"]

    def __call__(self, url, payload):
        self.sent.append(payload)
        out = {"ok": True, "timer": {"running": False}, "inbox": [], "cmd": ""}
        if self.proto >= 2:
            out["proto"] = 2
            ack = payload.get("cmd_ack") or ""
            if self.ignore_ack:
                self.ignore_ack -= 1
                ack = ""
            if self.cmd and ack == self.cmd["id"]:
                self.last = {"id": self.cmd["id"], "state": "done"}
                self.cmd = None
            if self.cmd:
                out.update(cmd="pc_stop", cmd_id=self.cmd["id"], cmd_at=self.cmd["at"])
                if int(payload.get("proto") or 0) < 2:
                    self.cmd = None
        elif self.cmd:
            out["cmd"] = "pc_stop"
            self.cmd = None   # 古い版：渡す前に消す
        if self.lose_reply:
            self.lose_reply -= 1
            raise http_json.HttpError("接続できません: TimeoutError")
        return out


@pytest.fixture()
def gas(db, monkeypatch):
    crud.set_setting(db, "gas_url", "https://script.example.invalid/exec")
    crud.set_setting(db, "gas_token", "t")
    crud.set_setting(db, "gcal_enabled", True)
    db.commit()
    fake = FakeGas()
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    return fake


class Pc:
    """PC の計測（pc_timer）と止める処理（pc_stop）の作りもの"""

    def __init__(self, running=True, task="数学", started_ms=None, auto=False):
        self.state = {"running": running, "task": task, "source": "widget",
                      "started": started_ms or int(clock.timestamp() * 1000) - 600_000,
                      "awaiting": False, "auto_pending": 0}
        if auto:
            self.state["auto"] = True
        self.stops = 0

    def timer(self):
        return dict(self.state)

    def stop(self):
        self.stops += 1
        was = self.state["running"]
        self.state["running"] = False
        return "widget" if was else ""


def _sync(db, pc):
    return gcal_sync.phone_sync_once(db, pc.timer, pc.stop)


# ---------- 合図を失わない・2回実行しない ----------
def test_stop_is_kept_until_ack_even_if_reply_is_lost(db, gas):
    pc = Pc()
    cid = gas.stop()
    gas.lose_reply = 1
    with pytest.raises(Exception):
        _sync(db, pc)            # Apps Script は合図を渡したが、返事が PC に届かない
    assert pc.stops == 0
    _sync(db, pc)                # 同じ合図がもう一度届く → 実行
    assert pc.stops == 1
    assert gas.cmd is not None   # まだ受け取りを返していない
    _sync(db, pc)                # 受け取りを返す
    assert gas.sent[-1]["cmd_ack"] == cid
    assert gas.cmd is None and gas.last == {"id": cid, "state": "done"}
    assert pc.stops == 1


def test_same_command_twice_runs_once(db, gas):
    """実行した後、受け取りの返事が Apps Script に届かず、同じ番号がもう一度届いても2回止めない"""
    pc = Pc()
    gas.stop()
    _sync(db, pc)
    assert pc.stops == 1
    pc.state["running"] = True   # 合図の前から動いている計測が、まだ止まっていないように見えても
    gas.ignore_ack = 1           # 受け取りの返事が Apps Script に届かなかった：同じ番号がもう一度届く
    _sync(db, pc)
    assert gas.cmd is not None
    assert pc.stops == 1         # 同じ番号は実行しない
    _sync(db, pc)
    assert gas.cmd is None


def test_command_older_than_current_timer_is_not_run(db, gas):
    """PC を再起動して番号を忘れても、合図より後に始めた計測は止めない（受け取りだけ返す）"""
    now_ms = int(clock.timestamp() * 1000)
    pc = Pc(started_ms=now_ms)
    cid = gas.stop(at_ms=now_ms - 60_000)
    _sync(db, pc)
    assert pc.stops == 0
    _sync(db, pc)
    assert gas.sent[-1]["cmd_ack"] == cid and gas.cmd is None


def test_stop_when_pc_not_measuring_is_acked(db, gas):
    pc = Pc(running=False)
    cid = gas.stop()
    _sync(db, pc)
    _sync(db, pc)
    assert gas.cmd is None
    assert gas.sent[-1]["pc_timer"]["last_stop"] == {"cmd_id": cid, "state": "none", "task": "",
                                                      "minutes": 0, "credited": 0}


# ---------- 新旧の組み合わせ ----------
def test_old_apps_script_command_runs_once(db, gas):
    """古い Apps Script：番号の無い合図が1回だけ届く（届けた時点で消す）。そのまま1回実行する"""
    gas.proto = 0
    pc = Pc()
    gas.stop()
    _sync(db, pc)
    _sync(db, pc)
    assert pc.stops == 1
    assert gas.sent[0]["proto"] == 2   # 新しい本体は版を名乗る（古い Apps Script は読まない）


def test_new_apps_script_with_old_pc_delivers_once():
    """新しい Apps Script × 古い本体（proto を送らない）：FakeGas と gas_bridge.gs は1回だけ渡して消す
    （gas/tests/phone_bridge.test.js で同じことを確かめている）"""
    g = FakeGas(proto=2)
    g.stop()
    assert g("u", {"action": "phone_sync"})["cmd"] == "pc_stop"
    assert g("u", {"action": "phone_sync"})["cmd"] == ""


def test_interval_depends_on_apps_script_version(db, gas):
    pc = Pc(running=True)
    assert gcal_sync.phone_interval(pc.timer()) == gcal_sync.PHONE_POLL_SECONDS   # まだ分からない：以前の30秒
    _sync(db, pc)
    assert gcal_sync.phone_interval(pc.timer()) == gcal_sync.PHONE_POLL_FAST_SECONDS
    assert gcal_sync.phone_interval({"running": False}) == gcal_sync.PHONE_POLL_IDLE_SECONDS
    gas.proto = 0
    _sync(db, pc)
    assert gcal_sync.phone_interval(pc.timer()) == gcal_sync.PHONE_POLL_SECONDS


# ---------- 止めた結果 ----------
def _add_log(db, minutes, credited, content="数学", bgm="設定BGM"):
    crud.add_log(db, clock.now().strftime("%Y-%m-%d %H:%M:%S"), "勉強", content, bgm, minutes,
                 credited_minutes=credited)
    db.commit()


def test_stop_result_recorded_with_credited_minutes(db, gas):
    pc = Pc()
    cid = gas.stop()
    _sync(db, pc)
    r = gas.sent[-1]["pc_timer"].get("last_stop")
    assert r is None or r["state"] == "waiting"
    _add_log(db, 205, 6)
    _add_log(db, 30, 30, content="📱 単語", bgm="スマホ")   # スマホのタイマーの取り込みは数えない
    _sync(db, pc)
    assert gas.sent[-1]["pc_timer"]["last_stop"] == {"cmd_id": cid, "state": "recorded", "task": "数学",
                                                      "minutes": 205, "credited": 6}


def test_stop_result_awaiting_pick(db, gas):
    """「あとで決める」で始めた計測：PC の小窓で項目を選ぶまで記録されない（依頼者の決定：PC で選ぶまで待つ）"""
    pc = Pc(task="（タスク未選択）")
    gas.stop()
    _sync(db, pc)
    pc.state["awaiting"] = True
    _sync(db, pc)
    assert gas.sent[-1]["pc_timer"]["last_stop"]["state"] == "awaiting"
    assert gas.sent[-1]["pc_timer"]["awaiting"] is True


def test_stop_result_auto_pending(db, gas):
    """自動のタイマーをスマホで止めた：保留ができたら「PC で答えるまで数えません」"""
    pc = Pc(task="自動で計測", auto=True)
    gas.stop()
    _sync(db, pc)
    pc.state["auto_pending"] = 1
    _sync(db, pc)
    ls = gas.sent[-1]["pc_timer"]["last_stop"]
    assert ls["state"] == "pending_auto"


def test_stop_result_no_record_after_wait(db, gas, monkeypatch):
    pc = Pc()
    gas.stop()
    _sync(db, pc)
    later = clock.timestamp() + gcal_sync.STOP_RESULT_WAIT_SECONDS + 1
    monkeypatch.setattr(clock, "timestamp", lambda: later)
    _sync(db, pc)
    assert gas.sent[-1]["pc_timer"]["last_stop"]["state"] == "no_record"


# ---------- 送る量を減らす ----------
def test_choices_sent_only_when_changed_for_new_apps_script(db, gas):
    pc = Pc(running=False)
    _sync(db, pc)
    assert gas.sent[-1].get("choices")
    _sync(db, pc)
    assert "choices" not in gas.sent[-1]
    db.add(models.TodoItem(kind="must", title="レポート", weekdays="", start="", end="", enabled=True,
                           created=clock.today_str(), date=clock.today_str()))
    db.commit()
    _sync(db, pc)
    assert gas.sent[-1].get("choices")


def test_choices_always_sent_to_old_apps_script(db, gas):
    gas.proto = 0
    pc = Pc(running=False)
    _sync(db, pc)
    _sync(db, pc)
    assert gas.sent[-1].get("choices")


def test_inbox_after_is_last_imported_ts(db, gas):
    crud.set_setting(db, "phone_last_ts", 1234.5)
    db.commit()
    _sync(db, Pc(running=False))
    assert gas.sent[-1]["inbox_after"] == 1234.5


# ---------- ループ：変わったらすぐ・失敗したら待つ ----------
class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def test_poller_sends_immediately_when_pc_state_changes(monkeypatch):
    calls = []
    monkeypatch.setattr(gcal_sync, "phone_poll_once", lambda a, b: calls.append(1) or True)
    t = Clock(1_000_000.0)
    monkeypatch.setattr(clock, "timestamp", t)
    pc = Pc(running=False)
    gcal_sync._SYNC["proto"] = 2
    poller = gcal_sync.PhonePoller(pc.timer, pc.stop)
    poller()
    assert len(calls) == 1
    t.t += 3
    poller()
    assert len(calls) == 1                     # 変わっていない：15秒までは呼ばない
    pc.state["running"] = True                 # PC で始めた → すぐ送る
    poller()
    assert len(calls) == 2
    t.t += 4
    poller()
    assert len(calls) == 2
    t.t += 1                                   # 計測中は5秒ごと
    poller()
    assert len(calls) == 3


def test_poller_sends_ack_right_away(monkeypatch):
    calls = []
    monkeypatch.setattr(gcal_sync, "phone_poll_once", lambda a, b: calls.append(1) or True)
    t = Clock(1_000_000.0)
    monkeypatch.setattr(clock, "timestamp", t)
    pc = Pc(running=False)
    gcal_sync._SYNC["proto"] = 2
    poller = gcal_sync.PhonePoller(pc.timer, pc.stop)
    poller()
    gcal_sync._SYNC.update(ack="c1", ack_sent=False)   # 合図を実行した（受け取りをまだ返していない）
    t.t += gcal_sync.PHONE_MIN_GAP_SECONDS
    poller()
    assert len(calls) == 2


def test_poller_backs_off_after_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(gcal_sync, "phone_poll_once", lambda a, b: calls.append(1) or False)
    t = Clock(1_000_000.0)
    monkeypatch.setattr(clock, "timestamp", t)
    pc = Pc(running=True)
    gcal_sync._SYNC["proto"] = 2
    poller = gcal_sync.PhonePoller(pc.timer, pc.stop)
    poller()
    t.t += gcal_sync.PHONE_POLL_FAST_SECONDS
    pc.state["task"] = "英語"
    poller()
    assert len(calls) == 1   # 通信できない・Apps Script がエラーの間は30秒待つ
    t.t += gcal_sync.PHONE_FAIL_BACKOFF_SECONDS
    poller()
    assert len(calls) == 2


def test_poll_once_reports_failure(db, gas, monkeypatch):
    """PC 側から Apps Script に届かない：phone_error に残して False（ループは30秒待つ）"""
    class S:
        def __enter__(self):
            return db

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(gcal_sync, "SessionLocal", S)
    gas.lose_reply = 1
    assert gcal_sync.phone_poll_once(lambda: {"running": False}, lambda: "") is False
    assert "TimeoutError" in crud.get_setting(db, "gcal_status")["phone_error"]
    assert gcal_sync.phone_poll_once(lambda: {"running": False}, lambda: "") is True
    assert crud.get_setting(db, "gcal_status").get("phone_error") is None


def test_recorded_since_skips_phone_logs(db):
    base = sessions.latest_log_id(db)
    _add_log(db, 10, 4)
    _add_log(db, 30, 30, content="📱 単語", bgm="スマホ")
    _add_log(db, 5, None)
    assert sessions.recorded_since(db, base) == (2, 15, 9)
