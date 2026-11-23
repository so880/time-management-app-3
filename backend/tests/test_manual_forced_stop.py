"""手で始めたタイマーを本体が自動で止めたとき（2026-11-22 依頼者の希望）のテスト。
- 手のタイマー（小窓）をゲームを開いたことで止めたら、尋ねずに、止めた時点までの分を記録する
  （項目を選んでいればその項目、選んでいなければ「勉強」。記録のしかたは手で止めたときと同じ POST /api/logs）
- ゲームを開いた後の時間は入れない（区切りは最後に「ゲームなし」と分かった時刻。数える分も区切りまで）
- 自動のタイマーへの「止めて」の指示（auto_stop）で、手のタイマーを止めない
- 自動のタイマーの動き（保留して尋ねる）は変えない
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import clock, crud, main, models, policy, widget_api
from app.database import get_db
from app.services import autotimer, presence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from widget import session, state  # noqa: E402

DAY = datetime(2026, 11, 21)


def at(h, m=0, s=0):
    return DAY.replace(hour=h, minute=m, second=s)


class WidgetClock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self):
        return self.t


class _NoClose:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    autotimer.reset_memory()
    monkeypatch.setattr(state, "SESSION_FILE", tmp_path / "quick_widget_session.json")
    yield
    autotimer.reset_memory()


@pytest.fixture()
def now(monkeypatch):
    def freeze(when: datetime) -> float:
        monkeypatch.setattr(clock, "now", lambda: when)
        monkeypatch.setattr(clock, "timestamp", lambda: when.timestamp())
        return when.timestamp()
    return freeze


@pytest.fixture()
def gated(db):
    """在席判定オン・本番（席にいた分だけを数える日）"""
    crud.set_setting(db, presence.KEY_ENABLED, True)
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": "2000-01-01", "stop_from": "", "calibrated_at": ""})
    db.commit()
    return db


@pytest.fixture()
def client(db, monkeypatch):
    main.app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(widget_api, "SessionLocal", lambda: _NoClose(db))
    yield TestClient(main.app, base_url="http://127.0.0.1")
    main.app.dependency_overrides.clear()


def minutes(db, start: datetime, n: int, state_: str = "P"):
    for i in range(n):
        d, hm = presence._minute_key(start.timestamp() + 60 * i)
        row = db.get(models.PresenceMinute, (d, hm))
        if row is None:
            row = models.PresenceMinute(date=d, minute=hm, state=state_, samples=30, detected=30, dark=0,
                                        liveness_ok=True)
            db.add(row)
        row.state = state_
    db.flush()


def pc(t0: datetime, t1: datetime, game=False, step=10):
    t = t0.timestamp()
    while t <= t1.timestamp():
        autotimer.note_pc(game, False, "game.exe" if game else "", now_ts=t)
        t += step


def view(**kw):
    base = dict(alive=True, supports_auto=True, last_ping=0.0)
    base.update(kw)
    return autotimer.TimerView(**base)


# ---------- 再現：手のタイマーをゲームで止めると、尋ねるか記録されない ----------
def test_game_stop_of_manual_timer_records_without_asking(gated, client, now):
    """10:00 に手で始めた（項目は「あとで決める」）。10:12:00 にゲームを開いた → 本体が止める。
    尋ねずに 10:11:50（最後に「ゲームなし」と分かった時刻）までの 11分を「勉強」として記録する。
    10:05 は勉強ではない（X）の分：数える分は区切りまでの席にいた分（10分）。ゲームの後の秒は数えない"""
    minutes(gated, at(10, 0), 14)
    minutes(gated, at(10, 5), 1, state_="X")
    gated.commit()
    t0 = at(10, 0).timestamp()
    wclock = WidgetClock(t0)
    s = session.TimerSession(wclock)
    assert s.start()   # 手で始めた（項目を選んでいない）
    for i in range(0, 721, 20):   # 小窓の ping（本体が計測を確かめる）
        now(at(10, 0) + timedelta(seconds=i))
        wclock.t = t0 + i
        client.post("/api/widget/ping", json=s.ping_payload())
    pc(at(9, 59, 50), at(10, 11, 50))
    pc(at(10, 12, 0), at(10, 12, 0), game=True)
    ts = now(at(10, 12, 2))
    widget_api.autotimer_tick(ts)
    cmd = client.get("/api/widget/command", params={"ack": 0}).json()
    assert cmd["stop"] is True
    assert cmd["record_reason"] == autotimer.REASONS["game"]
    assert cmd["cut_at"] == at(10, 11, 50).timestamp()

    # 小窓：指示を受け取って止める（尋ねない）
    wclock.t = at(10, 12, 3).timestamp()
    act = session.CommandInbox().decide(cmd, running=s.running, awaiting=False, auto=s.auto)
    assert act[0] == "forced_stop"
    outcome = s.stop_forced(act[1]["cut_at"])
    assert outcome[0] == "record"
    item = outcome[1]
    assert item == {"task": "勉強", "minutes": 11, "at": at(10, 11, 50).timestamp()}
    assert s.awaiting is None and state.pending_to_send(awaiting=False) == [item]
    client.post("/api/widget/state", json=s.ping_payload())
    r = client.post("/api/logs", json=session.record_payload(item)).json()
    assert r["recorded_minutes"] == 11 and r["credited_minutes"] == 10
    log = gated.query(models.ActivityLog).one()
    assert log.content == "勉強" and log.minutes == 11 and log.credited_minutes == 10
    assert crud.study_minutes(gated) == 10
    msg = session.forced_message(act[1]["reason"], item, r)
    assert msg == "ゲームを開いたので止めました。「勉強」11分を記録しました"


def test_game_stop_keeps_selected_task(gated):
    """項目（習慣など）を選んで始めていれば、その項目として記録する（手で止めたときと同じ）"""
    wclock = WidgetClock(at(10, 0).timestamp())
    s = session.TimerSession(wclock)
    s.select("SPI")
    s.start()
    wclock.t = at(10, 25, 30).timestamp()
    kind, item = s.stop_forced(at(10, 25, 20).timestamp())
    assert kind == "record" and item == {"task": "SPI", "minutes": 25, "at": at(10, 25, 20).timestamp()}


def test_forced_stop_with_nothing_to_record(gated):
    """ゲームを開いたまま始めた（区切りが始めた時刻より前）：記録する分は無い（1分にもしない）"""
    wclock = WidgetClock(at(10, 0).timestamp())
    s = session.TimerSession(wclock)
    s.start()
    wclock.t = at(10, 0, 20).timestamp()
    assert s.stop_forced(at(9, 59, 50).timestamp()) == ("empty", 0)
    assert state.load() == {"session": None, "pending": []}
    assert s.can_start()


def test_forced_stop_on_auto_session_still_asks(gated):
    """自動の計測は今までどおり小窓では記録しない（本体が保留にして尋ねる）"""
    wclock = WidgetClock(at(10, 10).timestamp())
    s = session.TimerSession(wclock)
    s.start(auto="auto-1", start_at=at(10, 0).timestamp())
    assert s.stop_forced(at(10, 9).timestamp()) == ("auto", "auto-1")
    assert state.load()["pending"] == []


# ---------- 区切りの時刻 ----------
def test_cut_at_is_last_report_without_game(gated, now):
    started = at(10, 0).timestamp()
    pc(at(10, 4), at(10, 5))
    pc(at(10, 5, 10), at(10, 5, 30), game=True)
    ts = now(at(10, 5, 31))
    acts = autotimer.tick(gated, view(running=True, started_at=started), ts)
    stop = next(a for a in acts if a["do"] == "stop_manual")
    assert stop["reason"] == "game" and stop["cut_at"] == at(10, 5).timestamp()


def test_cut_at_never_before_start_and_bounded_when_reports_missing(gated, now):
    # ゲームを開いたまま始めた：区切りは始めた時刻（0分）
    pc(at(9, 50), at(10, 1), game=True)
    ts = now(at(10, 1, 1))
    acts = autotimer.tick(gated, view(running=True, started_at=at(10, 0).timestamp()), ts)
    assert next(a for a in acts if a["do"] == "stop_manual")["cut_at"] == at(10, 0).timestamp()
    # PC の様子が途切れていた（最後の「ゲームなし」が古い）：初めてゲームを見た時刻の AUTOTIMER_PC_STALE_SEC 前まで
    autotimer.reset_memory()
    pc(at(10, 30), at(10, 30))
    pc(at(10, 50), at(10, 50, 10), game=True)
    ts = now(at(10, 50, 11))
    acts = autotimer.tick(gated, view(running=True, started_at=at(10, 0).timestamp()), ts)
    cut = next(a for a in acts if a["do"] == "stop_manual")["cut_at"]
    assert cut == at(10, 50).timestamp() - policy.AUTOTIMER_PC_STALE_SEC


# ---------- 自動のタイマーとの取り違え ----------
def test_auto_stop_command_never_stops_manual_timer(client, now):
    ts = now(at(10, 0))
    widget_api.widget.update(widget_api.schemas.WidgetPing(running=True, task="", started_at=ts - 600,
                                                          sent_at=ts, features=["auto"]), ts)
    widget_api.widget.set_command(stop=True, auto_stop="auto-1")   # 自動の計測を止める指示が残っていた
    assert client.get("/api/widget/command", params={"ack": 0}).json() == {}
    # 小窓の側でも、自動の計測の番号が違えば止めない
    box = session.CommandInbox()
    assert box.decide({"id": 1, "stop": True, "auto_stop": "auto-1"}, running=True, awaiting=False) is None
    assert box.decide({"id": 2, "stop": True, "auto_stop": "auto-1"}, running=True, awaiting=False,
                      auto="auto-2") is None
    assert box.decide({"id": 3, "stop": True, "auto_stop": "auto-1"}, running=True, awaiting=False,
                      auto="auto-1") == ("stop",)


def test_app_stop_still_asks(client, now):
    """アプリ・スマホからの「止めて」（本人の操作）は今までどおり（項目が無ければ小窓で選ぶ）"""
    ts = now(at(10, 0))
    widget_api.widget.update(widget_api.schemas.WidgetPing(running=True, task="", started_at=ts - 600,
                                                          sent_at=ts, features=["auto"]), ts)
    assert client.post("/api/widget/stop").status_code == 200
    cmd = client.get("/api/widget/command", params={"ack": 0}).json()
    assert cmd["stop"] is True and "record_reason" not in cmd
    assert session.CommandInbox().decide(cmd, running=True, awaiting=False) == ("stop",)
