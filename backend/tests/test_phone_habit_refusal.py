"""習慣のタイマーはスマホから始められない（2026-11-09 依頼者の決定 B）。Apps Script のスマホのページの道のテスト。
（Tailscale のスマホのホームの道は test_remote_access.py の test_remote_cannot_start_gate_habit）

- スマホのページに送る「何をやる？」の選択肢に、解放の条件に入る習慣を入れない（記録だけの習慣は入れる）。表示用は habits_all
- スマホのタイマーで習慣の名前を計測しても、記録しない（勉強時間にも入れない）。断ったことを gcal_status.phone_refused に残す
- スマホのタイマーが習慣を計測中でも、PC には計測中と見せない。PC の小窓は始めない
- スマホから始めた計測（名前の先頭に 📱）は、記録の印が何であっても習慣の計測に数えない
"""
from datetime import datetime

import pytest
from sqlalchemy import select

from app import clock, crud, gcal_sync, models, phone_inbox, sessions, widget_api
from app.services import quota


@pytest.fixture()
def hdb(db, today):
    wd = str(clock.today().weekday())
    db.add(models.TodoItem(kind="habit", title="英語", weekdays=wd, start="10:00", end="11:00", enabled=True, created=""))
    db.add(models.TodoItem(kind="habit", title="筋トレ", weekdays=wd, start="06:00", end="06:30", enabled=True, created=""))
    db.commit()
    gym = db.execute(select(models.TodoItem).where(models.TodoItem.title == "筋トレ")).scalar_one()
    crud.set_setting(db, "habit_options", {str(gym.id): {"record_only": True}})
    db.commit()
    return db


def test_phone_choices_exclude_gate_habits(hdb):
    c = gcal_sync.build_phone_choices(hdb)
    assert [h["title"] for h in c["habits"]] == ["筋トレ"]
    assert {h["title"] for h in c["habits_all"]} == {"英語", "筋トレ"}


def test_phone_timer_for_habit_is_refused_not_recorded(hdb, today):
    ts = datetime.now().timestamp()
    assert phone_inbox.import_one(hdb, {"task": "英語", "minutes": 60}, ts, {}) is True
    hdb.commit()
    assert crud.study_minutes(hdb, today) == 0
    assert quota.habit_minutes_on(hdb, today) == {}
    st = crud.get_setting(hdb, "gcal_status") or {}
    assert st["phone_refused"]["task"] == "英語" and st["phone_refused"]["minutes"] == 60
    # 記録だけの習慣・ほかの名前は今までどおり（勉強時間に入る。習慣の計測には数えない）
    assert phone_inbox.import_one(hdb, {"task": "数学", "minutes": 20}, ts, {}) is True
    hdb.commit()
    assert crud.study_minutes(hdb, today) == 20


def test_phone_running_habit_timer_not_shown_and_widget_not_started(hdb, monkeypatch):
    monkeypatch.setattr(gcal_sync, "_gas_target", lambda settings, msg: ("https://script.google.com/x", "t"))
    monkeypatch.setattr(gcal_sync, "_call_gas", lambda db, url, body, key, label: {
        "timer": {"running": True, "task": "英語", "started": int(clock.timestamp() * 1000) - 60000}, "inbox": []})
    r = gcal_sync.phone_sync_once(hdb, lambda: {"running": False}, lambda: "")
    assert r["timer"]["running"] is False
    assert (crud.get_setting(hdb, "gcal_status") or {})["phone_refused"]["task"] == "英語"
    assert widget_api.widget.take_command() == {}


def test_phone_prefixed_records_never_count_for_habits(hdb, today, frozen_now):
    now = frozen_now(datetime.combine(clock.today(), datetime.min.time()).replace(hour=12))
    sessions.record_session(hdb, category="勉強", content="📱 英語", minutes=60, end_ts=now.timestamp(), now=now)
    hdb.commit()
    assert quota.habit_minutes_on(hdb, today).get("英語", 0) == 0
    assert quota.auto_complete_habit_by_study(hdb, "📱 英語", 60, now) == ""
    assert quota.todo_today(hdb, now=now)["habits"][0]["done"] is False
