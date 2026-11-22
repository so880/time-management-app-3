"""📷 在席判定の試運転→本番（2026-11-10 依頼者の決定：調整を終えた翌日から数え方に使う）のテスト。
インメモリSQLite。実カメラには触れない（サンプルは作りもの）。"""
from datetime import datetime, time as dtime

import pytest
from fastapi.testclient import TestClient

from app import clock, crud, main, models, sessions
from app.database import get_db
from app.services import gate, presence, quota


def _today():
    return clock.today_str()


def _tomorrow():
    return clock.shift_day(_today(), 1)


def _at(h, m=0, day=None):
    return datetime.combine(day or clock.today(), dtime(h, m))


@pytest.fixture()
def at_time(monkeypatch):
    def freeze(when: datetime) -> datetime:
        monkeypatch.setattr(clock, "now", lambda: when)
        monkeypatch.setattr(clock, "timestamp", lambda: when.timestamp())
        return when
    return freeze


@pytest.fixture()
def client(db):
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app, base_url="http://127.0.0.1")
    main.app.dependency_overrides.clear()


def _enable(db, enforce=None):
    crud.set_setting(db, "presence_enabled", True)
    if enforce is not None:
        crud.set_setting(db, presence.KEY_ENFORCE, enforce)
    db.commit()


def _restrict(db):
    """今日の未完了の習慣を1つ作る（＝制限中）"""
    crud.set_setting(db, "todo_v1_migrated", True)
    wd = ",".join(str(i) for i in range(7))
    db.add(models.TodoItem(kind="habit", title="英語", weekdays=wd, start="", end="", enabled=True,
                           created="2026-01-01 00:00:00"))
    db.commit()


def _unrestrict(db):
    it = db.query(models.TodoItem).filter_by(kind="habit", title="英語").one()
    quota.mark_done(db, it.id, _today(), "full")
    db.commit()


def _absent_samples(start: datetime, minutes: int):
    """席にいない（顔なし・明るい）サンプル。2秒ごと"""
    return [{"ts": start.timestamp() + m * 60 + k * 2, "score": 0.0, "faces": 0, "brightness": 120.0,
             "idle_sec": 0.0, "detector": "yunet"} for m in range(minutes) for k in range(30)]


def _feed(db, samples, at_time):
    for i in range(0, len(samples), 5):
        part = samples[i:i + 5]
        now = datetime.fromtimestamp(part[-1]["ts"] + 0.5)
        at_time(now)
        presence.record_samples(db, part, now.timestamp())
    db.commit()


# ---------- 段階の判定 ----------
def test_mode_before_calibration_is_trial():
    s = {"presence_enabled": True}
    assert presence.enforced_on(s) is False and presence.gating_on(s) is False
    info = presence.mode_info(s)
    assert info["mode"] == "trial" and "調整を終えた翌日から" in info["mode_label"]
    assert presence.mode_info({})["mode"] == "off"


def test_calibration_schedules_tomorrow_and_label_shows_date():
    today = "2026-11-10"
    v = presence.enforce_after_calibration({}, today, at="2026-11-10 20:00:00")
    assert v == {"from": "2026-11-11", "stop_from": "", "calibrated_at": "2026-11-10 20:00:00"}
    s = {"presence_enabled": True, presence.KEY_ENFORCE: v}
    assert presence.gating_on(s, today) is False
    assert presence.gating_on(s, "2026-11-11") is True
    info = presence.mode_info(s, today)
    assert info["mode"] == "trial" and info["trial_until"] == "2026-11-11"
    assert "11月11日から数え方に使います" in info["mode_label"]
    assert presence.mode_info(s, "2026-11-11")["mode"] == "on"
    # 在席判定がオフなら本番の日でも数え方はタイマーのまま
    assert presence.gating_on({presence.KEY_ENFORCE: v}, "2026-11-12") is False


def test_recalibration_never_delays_enforcement():
    on = {"presence_enabled": True, presence.KEY_ENFORCE: {"from": "2026-11-05", "stop_from": "", "calibrated_at": ""}}
    v = presence.enforce_after_calibration(on, "2026-11-10")
    assert v["from"] == "2026-11-05"   # すでに本番：そのまま
    sched = {presence.KEY_ENFORCE: {"from": "2026-11-11", "stop_from": "", "calibrated_at": ""}}
    assert presence.enforce_after_calibration(sched, "2026-11-10")["from"] == "2026-11-11"
    # 試運転に戻る予定があっても、調整を終えれば取り消す（厳しくする側）
    stopping = {presence.KEY_ENFORCE: {"from": "2026-11-05", "stop_from": "2026-11-11", "calibrated_at": ""}}
    v = presence.enforce_after_calibration(stopping, "2026-11-10")
    assert v["from"] == "2026-11-05" and v["stop_from"] == ""
    # 一度試運転に戻った後の調整は翌日から（試運転だった過去の日を本番にしない）
    back = {presence.KEY_ENFORCE: {"from": "2026-11-01", "stop_from": "2026-11-05", "calibrated_at": ""}}
    v = presence.enforce_after_calibration(back, "2026-11-10")
    assert v["from"] == "2026-11-11" and v["stop_from"] == ""


def test_stop_change_is_loosening_and_from_tomorrow():
    on = {"presence_enabled": True, presence.KEY_ENFORCE: {"from": "2026-11-05", "stop_from": "", "calibrated_at": ""}}
    v, looser = presence.enforce_stop_change(on, "2026-11-10")
    assert looser is True and v["stop_from"] == "2026-11-11"
    s = {**on, presence.KEY_ENFORCE: v}
    assert presence.gating_on(s, "2026-11-10") is True    # 今日は本番のまま
    assert presence.gating_on(s, "2026-11-11") is False
    # 本番になる予定の取り消しも同じ（翌日から＝本番にならない）
    sched = {"presence_enabled": True, presence.KEY_ENFORCE: {"from": "2026-11-11", "stop_from": "", "calibrated_at": ""}}
    v, looser = presence.enforce_stop_change(sched, "2026-11-10")
    assert looser is True and presence.gating_on({**sched, presence.KEY_ENFORCE: v}, "2026-11-11") is False
    # 調整がまだ・すでに戻す予定があるなら書かない
    assert presence.enforce_stop_change({}, "2026-11-10") == (None, False)
    assert presence.enforce_stop_change({**on, presence.KEY_ENFORCE: v}, "2026-11-10") == (None, False)


# ---------- 数え方 ----------
def test_trial_counts_timer_minutes_and_enforced_day_counts_presence_only(db, at_time):
    _enable(db)   # 試運転（調整がまだ）
    _feed(db, _absent_samples(_at(10), 30), at_time)   # 30分ずっと席にいない
    now = at_time(_at(10, 30))
    rec = sessions.record_session(db, category="勉強", content="数学", minutes=30, end_ts=now.timestamp(), now=now)
    db.commit()
    assert rec.logs[-1].credited_minutes == 30 and crud.study_minutes(db, _today()) == 30
    assert presence.status_now(db)["warn"] == ""   # 試運転では小窓にオレンジの注意を出さない
    assert presence.status_now(db)["mode"] == "trial"
    # 本番の日（今日から本番の設定にした場合）：席にいなかった分は数えない
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": _today(), "stop_from": "", "calibrated_at": ""})
    db.commit()
    _feed(db, _absent_samples(_at(11), 30), at_time)
    now = at_time(_at(11, 30))
    rec = sessions.record_session(db, category="勉強", content="数学", minutes=30, end_ts=now.timestamp(), now=now)
    db.commit()
    assert rec.logs[-1].credited_minutes == 0
    assert crud.study_minutes(db, _today()) == 30   # 試運転のときの30分だけ
    assert gate.gate_state(db, now)["study_measured_minutes"] == 60
    assert presence.status_now(db)["mode"] == "on"


def test_trial_pending_minutes_count_for_habit(db, at_time):
    crud.set_setting(db, "todo_v1_migrated", True)
    wd = ",".join(str(i) for i in range(7))
    db.add(models.TodoItem(kind="habit", title="SPI", weekdays=wd, start="10:00", end="10:20", enabled=True,
                           created="2026-01-01 00:00:00"))
    _enable(db)
    now = at_time(_at(10, 21))
    # 試運転：計測中の分（在席の分が渡されなくても）は、タイマーの分のまま数える
    assert quota.auto_complete_habit_by_study(db, "SPI", 20, now) == "full"


def test_phone_study_not_counted_only_when_enforced(db, at_time):
    """スマホ（Apps Script）の記録は PC のカメラに映らない：本番の日は勉強目標に数えない、試運転の日は数える"""
    _enable(db)
    now = at_time(_at(15))
    sessions.record_session(db, category="勉強", content="📱 英単語", minutes=20, end_ts=now.timestamp(),
                            now=now, habit=False)
    db.commit()
    assert crud.study_minutes(db, _today()) == 20
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": _today(), "stop_from": "", "calibrated_at": ""})
    db.commit()
    now = at_time(_at(16))
    sessions.record_session(db, category="勉強", content="📱 英単語", minutes=20, end_ts=now.timestamp(),
                            now=now, habit=False)
    db.commit()
    assert crud.study_minutes(db, _today()) == 20


# ---------- API：調整を終えると翌日から・戻すのは制限中は 423 ----------
def test_calibration_finish_schedules_tomorrow(db, client, monkeypatch):
    from app import presence_api
    _enable(db)
    t = [_at(10).timestamp()]
    monkeypatch.setattr(clock, "timestamp", lambda: t[0])
    monkeypatch.setattr(clock, "now", lambda: datetime.fromtimestamp(t[0]))
    monkeypatch.setattr(presence_api, "class_blocks", lambda db, day: [])
    assert client.post("/api/presence/calibration/start").status_code == 200
    t[0] += presence.CALIBRATION_TOTAL_MIN * 60 + 1
    r = client.post("/api/presence/calibration/finish").json()
    assert r["mode"]["mode"] == "trial" and r["mode"]["trial_until"] == _tomorrow()
    saved = crud.get_setting(db, presence.KEY_ENFORCE)
    assert saved["from"] == _tomorrow() and saved["calibrated_at"]
    cfg = client.get("/api/presence/config").json()
    assert cfg["mode"] == "trial" and cfg["enforce_from"] == _tomorrow()


def test_enforce_setting_is_protected_from_settings_api(db):
    from app import gate_api
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        gate_api.check_settings_change(db, {presence.KEY_ENFORCE: {"from": "", "stop_from": ""}})
    assert e.value.status_code == 423


def test_stop_enforce_refused_while_restricted_then_from_tomorrow(db, client):
    _enable(db, {"from": "2000-01-01", "stop_from": "", "calibrated_at": ""})
    _restrict(db)
    r = client.post("/api/presence/enforce/stop")
    assert r.status_code == 423
    assert crud.get_setting(db, presence.KEY_ENFORCE)["stop_from"] == ""
    _unrestrict(db)
    r = client.post("/api/presence/enforce/stop")
    assert r.status_code == 200
    j = r.json()
    assert j["mode"] == "on" and j["enforce_stop_from"] == _tomorrow()   # 今日は本番のまま
    s = crud.get_all_settings(db)
    assert presence.gating_on(s) is True and presence.gating_on(s, _tomorrow()) is False


def test_cancel_scheduled_enforcement_is_also_refused_while_restricted(db, client):
    _enable(db, {"from": _tomorrow(), "stop_from": "", "calibrated_at": ""})
    _restrict(db)
    assert client.post("/api/presence/enforce/stop").status_code == 423
    assert presence.gating_on(crud.get_all_settings(db), _tomorrow()) is True


def test_widget_ping_reports_mode(db, client, monkeypatch):
    from app import widget_api
    _enable(db, {"from": _tomorrow(), "stop_from": "", "calibrated_at": ""})
    monkeypatch.setattr(widget_api, "SessionLocal", lambda: _NoClose(db))
    monkeypatch.setattr(widget_api.widget, "running", True, raising=False)
    monkeypatch.setattr(widget_api.widget, "task", "", raising=False)
    j = client.post("/api/widget/ping", json={"running": True, "elapsed_sec": 10}).json()
    assert j["presence_mode"] == "trial" and j["presence_from"] == _tomorrow() and j["presence_warn"] == ""


class _NoClose:
    """テスト用：SessionLocal() の代わりに同じセッションを with で渡す（閉じない）"""
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False
