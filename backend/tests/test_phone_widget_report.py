"""スマホに伝える PC の様子（2026-12-01 第3弾）：
- pc_timer_state：小窓が「何をやった？」の選び待ち（awaiting）・答え待ちの自動の計測の数（auto_pending）・自動の計測か（auto）
- 開始の指示（アプリ・スマホのホームの「始める」）が小窓に届かないまま期限（90秒）で失効したら、widget/status の
  start_failed で知らせる（以前は「開始しました」のまま）
- スマホのホームのまとめ（remote/summary）に、最後の記録（計測した分・数えた分）と答え待ちの自動の計測の数
"""
from datetime import datetime

from app import clock, crud, schemas, widget_api
from app.services import autotimer

W = widget_api.widget
TTL = widget_api.WIDGET_COMMAND_TTL


class _Session:
    """widget_api.SessionLocal の代わり（テストの db を使う。実際の DB に触れない）"""

    def __init__(self, db):
        self.db = db

    def __call__(self):
        return self

    def __enter__(self):
        return self.db

    def __exit__(self, *a):
        return False


def _ping(running, **kw):
    W.update(schemas.WidgetPing(running=running, **kw), clock.timestamp())


def test_pc_timer_state_reports_awaiting_and_auto_pending(db, monkeypatch):
    monkeypatch.setattr(widget_api, "SessionLocal", _Session(db))
    monkeypatch.setattr(autotimer, "pending_count", lambda day=None: 2)
    _ping(False, awaiting=True)
    st = widget_api.pc_timer_state()
    assert st["running"] is False and st["awaiting"] is True and st["auto_pending"] == 2


def test_pc_timer_state_marks_auto_session(monkeypatch):
    monkeypatch.setattr(autotimer, "pending_count", lambda day=None: 0)
    _ping(True, task=autotimer.TASK_LABEL, auto="a1", elapsed_sec=30)
    st = widget_api.pc_timer_state()
    assert st["running"] is True and st["auto"] is True and st["task"] == autotimer.TASK_LABEL


def test_start_command_expired_is_reported():
    W.set_command(start="SPI")
    now = clock.timestamp()
    assert W.start_failed(now) is None
    later = now + TTL + 1
    assert W.start_failed(later) == {"task": "SPI", "at": W.start_sent["at"]}


def test_start_command_taken_with_ack_is_not_failed():
    W.set_command(start="SPI")
    c = W.take_command(ack=0)
    assert c["start"] == "SPI"
    W.take_command(ack=c["id"])
    assert W.start_failed(clock.timestamp() + TTL + 1) is None


def test_start_command_taken_by_old_widget_is_not_failed():
    W.set_command(start="SPI")
    assert W.take_command()["start"] == "SPI"   # ack を送らない古い小窓：1回渡したら届いたとみなす
    assert W.start_failed(clock.timestamp() + TTL + 1) is None


def test_started_running_is_not_failed():
    W.set_command(start="SPI")
    _ping(True, task="SPI", elapsed_sec=1)
    assert W.start_failed(clock.timestamp() + TTL + 1) is None


def test_stop_replacing_start_and_auto_start_are_not_reported():
    W.set_command(start="SPI")
    W.set_command(stop=True)
    assert W.start_failed(clock.timestamp() + TTL + 1) is None
    W.set_command(start=autotimer.TASK_LABEL, auto={"id": "a", "started_at": 0})
    assert W.start_failed(clock.timestamp() + TTL + 1) is None   # 自動の開始は自動のタイマーが扱う


def test_widget_status_has_start_failed(monkeypatch):
    monkeypatch.setattr(widget_api.gcal_sync, "phone_timer_state", lambda: {"running": False, "task": "", "elapsed_sec": 0})
    W.set_command(start="英単語")
    W.start_sent["at"] -= TTL + 1
    assert widget_api.widget_status()["start_failed"]["task"] == "英単語"
    W.set_command(start="数学")
    assert widget_api.widget_status()["start_failed"] is None


def test_remote_summary_has_last_record_and_auto_pending(client, db, monkeypatch, at_time):
    at_time(datetime(2026, 12, 1, 14, 30))
    monkeypatch.setattr(autotimer, "pending_count", lambda day=None: 1)
    crud.add_log(db, "2026-12-01 14:26:20", "勉強", "就活", "設定BGM", 205, credited_minutes=6)
    crud.add_log(db, "2026-12-01 14:28:00", "勉強", "📱 単語", "スマホ", 10, credited_minutes=10)
    db.commit()
    s = client.get("/api/remote/summary").json()
    assert s["last_record"] == {"task": "就活", "minutes": 205, "credited": 6, "at": "14:26"}
    assert s["auto_pending"] == 1
