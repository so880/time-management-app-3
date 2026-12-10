"""第2弾（2026-12-01）：同じ時間を二重に数えない・手のタイマーは席を離れたら止める（依頼者の決定）。

- 小窓の手のタイマーの計測中は集中モードを始められない（409）。集中モードの二重開始で先の経過が消えない
- 集中モード中は小窓のタイマーを始められない（アプリ・スマホからの開始は 409、小窓で押した開始は記録せずに止める）
- PC の計測と重なった iPhone のタイマーの分は数えない（本体の受け取り側）
- 小窓が動いているのに二重に起動しない
- 自動のタイマーが始まらない理由・1分未満の記録の理由を、本体の不調に見えない文で出す
- 計測中に習慣の名前を変えても、その習慣の時間として数える
- 手で始めたタイマー（小窓・集中モード）は、席にいない（A）分が続いたら、離れた時刻までを記録して止める。
  カメラ停止・暗い・カメラが使えない・在席判定オフの日・タイマーだけで数える習慣では止めない。
  止めても数える分は増えず、解除も起きない
インメモリ SQLite と作りもののカメラの判定だけを使う。
"""
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import crud, focus_api, models, phone_inbox, schemas, sessions, widget_api, widget_sessions
from app.services import autotimer, gate, habit_options, presence, quota

DAY = datetime(2026, 12, 1)


def at(h, m=0, s=0):
    return DAY.replace(hour=h, minute=m, second=s)


class _NoClose:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, db):
    autotimer.reset_memory()
    monkeypatch.setattr(widget_api, "SessionLocal", lambda: _NoClose(db))
    yield
    autotimer.reset_memory()


def minutes(db, start: datetime, n: int, state: str = "P"):
    for i in range(n):
        d, hm = presence._minute_key(start.timestamp() + 60 * i)
        row = db.get(models.PresenceMinute, (d, hm))
        if row is None:
            row = models.PresenceMinute(date=d, minute=hm, state=state, samples=30, detected=30, dark=0,
                                        liveness_ok=True)
            db.add(row)
        row.state = state
    db.flush()


def widget_running(ts, task="数学", started=None, auto=""):
    widget_api.widget.update(schemas.WidgetPing(running=True, task=task, started_at=started or ts - 300,
                                                sent_at=ts, features=["auto"], auto=auto), ts)


def view(**kw):
    base = dict(alive=True, supports_auto=True, last_ping=0.0)
    base.update(kw)
    return autotimer.TimerView(**base)


def _habit(db, title="SPI", start="10:00", end="10:30"):
    it = models.TodoItem(kind="habit", title=title, weekdays="0,1,2,3,4,5,6", start=start, end=end, enabled=True,
                         created="2026-01-01 00:00:00")
    db.add(it)
    crud.set_setting(db, "todo_v1_migrated", True)
    db.commit()
    return it


def _focus(db, task="数学", start_ts=None, cat="勉強"):
    crud.update_state(db, {"current_task": {"カテゴリ": cat, "タスク": task, "duration": 30},
                           "start_time": start_ts, "page": "active"})
    db.commit()


# ---------- A1・A2：小窓と集中モードを同時に動かさない ----------
def test_focus_cannot_start_while_widget_manual_timer_runs(db, at_time):
    ts = at_time(at(10, 5)).timestamp()
    widget_running(ts)
    with pytest.raises(HTTPException) as e:
        focus_api.roulette_choose(schemas.ChooseBody(category="勉強", task="英語"), db)
    assert e.value.status_code == 409 and "小窓" in e.value.detail and "数学" in e.value.detail
    assert crud.state_view(db)["page"] != "active"


def test_focus_can_start_while_auto_timer_runs(db, at_time):
    """自動のタイマーは集中モードを始めると止まる（今までどおり。自動の区間は集中モードの開始まで）"""
    ts = at_time(at(10, 5)).timestamp()
    widget_running(ts, task=autotimer.TASK_LABEL, auto="auto-1")
    st = focus_api.roulette_choose(schemas.ChooseBody(category="勉強", task="英語"), db)
    assert st["page"] == "active"


def test_second_focus_start_does_not_erase_the_first(db, at_time):
    first = at_time(at(10, 0)).timestamp()
    _focus(db, "数学", first)
    at_time(at(10, 20))
    with pytest.raises(HTTPException) as e:
        focus_api.roulette_choose(schemas.ChooseBody(category="勉強", task="英語"), db)
    assert e.value.status_code == 409 and "数学" in e.value.detail
    assert crud.state_view(db)["start_time"] == first


def test_widget_start_refused_while_focus_mode(db, at_time):
    _focus(db, "数学", at_time(at(10, 0)).timestamp())
    with pytest.raises(HTTPException) as e:
        widget_api.widget_start(schemas.WidgetStart(task="英語"), db)
    assert e.value.status_code == 409 and "集中モード" in e.value.detail


def test_widget_started_on_its_own_during_focus_is_stopped_without_record(db, at_time):
    """小窓で ▶ を押した（本体を通らない開始）：記録せずに止める指示を出し、確かめた区間にも入れない"""
    ts = at_time(at(10, 5)).timestamp()
    _focus(db, "数学", at(10, 0).timestamp())
    widget_api.widget_ping(schemas.WidgetPing(running=True, task="英語", started_at=ts - 5, sent_at=ts,
                                              features=["auto"]))
    cmd = widget_api.widget.take_command(ts)
    assert cmd["stop"] is True and "集中モード" in cmd["record_reason"] and cmd["cut_at"] == pytest.approx(ts - 5)
    assert widget_sessions.observed_seconds(db, ts) == 0


# ---------- A3：iPhone のタイマーは PC の計測と重なった分を数えない ----------
def test_phone_record_overlapping_pc_log_is_not_counted_twice(db, at_time):
    at_time(at(11, 0))
    crud.add_log(db, "2026-12-01 10:30:00", "勉強", "数学", minutes=30, credited_minutes=30)   # PC：10:00〜10:30
    db.commit()
    phone_inbox._import_study(db, {"type": "study", "task": "英単語", "minutes": 40}, at(10, 50).timestamp())
    db.commit()
    rows = db.execute(select(models.ActivityLog).where(models.ActivityLog.bgm == "スマホ")).scalars().all()
    # iPhone：10:10〜10:50 のうち PC と重なる 10:10〜10:30（20分）は数えない
    assert sum(r.minutes for r in rows) == 20
    assert any("PC で計測していた 20分" in (r.note or "") for r in rows)


def test_phone_record_fully_inside_focus_mode_is_not_counted(db, at_time):
    at_time(at(10, 40))
    _focus(db, "数学", at(10, 0).timestamp())
    phone_inbox._import_study(db, {"type": "study", "task": "英単語", "minutes": 20}, at(10, 30).timestamp())
    db.commit()
    rows = db.execute(select(models.ActivityLog).where(models.ActivityLog.bgm == "スマホ")).scalars().all()
    assert sum(r.minutes for r in rows) == 0
    assert crud.study_minutes(db, "2026-12-01") == 0


# ---------- A5：小窓の二重起動 ----------
def test_widget_show_does_not_launch_second_widget(monkeypatch):
    launched = []
    monkeypatch.setattr(widget_api.subprocess, "Popen", lambda *a, **k: launched.append(a))
    monkeypatch.setattr(widget_api, "_widget_process_running", lambda: True)
    assert widget_api.widget_show() == {"ok": True, "already": True}
    monkeypatch.setattr(widget_api, "_widget_process_running", lambda: False)
    assert widget_api.widget_show()["already"] is False and len(launched) == 1


# ---------- A6・A7：理由の文 ----------
def test_auto_timer_explains_what_is_running_or_waiting(db, at_time):
    ts = at_time(at(10, 5)).timestamp()
    autotimer.tick(db, view(awaiting=True), ts)
    assert "何をやった" in autotimer.status(ts)["text"]
    autotimer.tick(db, view(running=True, started_at=ts - 60, task="数学"), ts)
    assert "数学" in autotimer.status(ts)["text"]


def test_short_record_reason(db, at_time):
    t = at(10, 0).timestamp()
    for k in range(3):   # 40秒だけ確かめた
        widget_sessions.observe(db, "数学", now=t + 20 * k)
    db.commit()
    at_time(at(10, 0, 41))
    r = focus_api.create_log(schemas.LogBody(content="数学", minutes=1, end_at=t + 40), db)
    assert r["recorded_minutes"] == 0 and r["reason"] == "short"
    at_time(at(11, 0))
    r = focus_api.create_log(schemas.LogBody(content="数学", minutes=5, end_at=t + 3000), db)
    assert r["recorded_minutes"] == 0 and r["reason"] == "unverified"


# ---------- A7：計測中に習慣の名前を変える ----------
def test_renaming_habit_while_timing_still_counts(db, at_time, client):
    it = _habit(db, "SPI")
    at_time(at(10, 20))
    crud.add_log(db, "2026-12-01 10:10:00", "勉強", "SPI", minutes=10, credited_minutes=10)
    db.commit()
    r = client.put(f"/api/todo/items/{it.id}", json={"kind": "habit", "title": "SPI演習", "weekdays": list(range(7)),
                                                     "start": "10:00", "end": "10:30", "enabled": True})
    assert r.status_code == 200
    # 小窓は古い名前のまま記録してくる
    rec = sessions.record_session(db, category="勉強", content="SPI", minutes=20, end_ts=at(10, 30).timestamp(),
                                  now=at(10, 30))
    db.commit()
    assert rec.logs[-1].content == "SPI演習"
    assert quota.habit_minutes_on(db, "2026-12-01").get("SPI演習") == 30
    assert quota.completion(db, it.id, "2026-12-01").level == "full"


# ---------- B：手のタイマーは席を離れたら止める ----------
def _away_tick(db, at_time, **kw):
    ts = at_time(at(10, 9, 30)).timestamp()
    return autotimer.tick(db, view(**kw), ts)


def test_manual_widget_timer_stops_after_away_minutes(gated, at_time):
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 3, "A")                # 10:05〜10:07 席にいない（3分）
    acts = _away_tick(gated, at_time, running=True, started_at=at(10, 0).timestamp(), task="数学")
    stop = next(a for a in acts if a["do"] == "stop_manual")
    assert stop["reason"] == "away" and stop["cut_at"] == at(10, 5).timestamp() and stop.get("resume") is True
    # 同じ計測には1回だけ
    assert not [a for a in _away_tick(gated, at_time, running=True, started_at=at(10, 0).timestamp(), task="数学")
                if a["do"] == "stop_manual"]


@pytest.mark.parametrize("state", ["D", "N"])
def test_dark_or_no_camera_does_not_stop(gated, at_time, state):
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 4, state)
    acts = _away_tick(gated, at_time, running=True, started_at=at(10, 0).timestamp(), task="数学")
    assert not [a for a in acts if a["do"] == "stop_manual"]


def test_two_minutes_away_does_not_stop(gated, at_time):
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 2, "A")
    minutes(gated, at(10, 7), 2, "P")
    acts = _away_tick(gated, at_time, running=True, started_at=at(10, 0).timestamp(), task="数学")
    assert not [a for a in acts if a["do"] == "stop_manual"]


def test_presence_off_day_does_not_stop(db, at_time):
    minutes(db, at(10, 0), 8, "A")
    acts = _away_tick(db, at_time, running=True, started_at=at(10, 0).timestamp(), task="数学")
    assert not [a for a in acts if a["do"] == "stop_manual"]


def test_trial_day_stops_like_auto_timer(db, at_time):
    """試運転の日：自動のタイマーと同じく、カメラの判定で止める（数え方は試運転のまま）"""
    crud.set_setting(db, presence.KEY_ENABLED, True)
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": "2999-01-01", "stop_from": "", "calibrated_at": ""})
    db.commit()
    minutes(db, at(10, 0), 3, "P")
    minutes(db, at(10, 3), 5, "A")
    acts = _away_tick(db, at_time, running=True, started_at=at(10, 0).timestamp(), task="数学")
    assert any(a["do"] == "stop_manual" and a["reason"] == "away" for a in acts)


def test_timer_only_habit_is_not_stopped(gated, at_time):
    it = _habit(gated, "筋トレ", "10:00", "10:30")
    at_time(datetime(2026, 11, 30, 12, 0))   # 画角外にする変更は翌日から効くので、前の日に設定しておく
    habit_options.set_habit_option(gated, it, True, 20, 30)
    gated.commit()
    minutes(gated, at(10, 0), 8, "A")
    acts = _away_tick(gated, at_time, running=True, started_at=at(10, 0).timestamp(), task="筋トレ")
    assert not [a for a in acts if a["do"] == "stop_manual"]


def test_focus_mode_stops_at_away_time_and_records_until_then(gated, at_time):
    _focus(gated, "数学", at(10, 0).timestamp())
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 3, "A")
    ts = at_time(at(10, 9, 30)).timestamp()
    autotimer.note_pc(False, False, now_ts=ts)
    acts = widget_api.autotimer_tick(ts)
    assert any(a["do"] == "stop_focus" and a["reason"] == "away" for a in acts)
    st = crud.state_view(gated)
    assert st["page"] == "dashboard" and st["current_task"] is None
    log = gated.execute(select(models.ActivityLog)).scalars().one()
    assert log.minutes == 5 and log.credited_minutes == 5 and log.date == "2026-12-01 10:05:00"
    last = widget_api.widget_status()["last_stop"]
    assert last["reason"] == "席を離れた" and last["task"] == "数学" and last["at_hm"] == "10:05"
    assert last["source"] == "app" and last["counted"]["credited_min"] == 5


def test_away_stop_never_adds_credit_nor_unlocks(gated, at_time):
    """止めることで数える分は増えず、習慣が完了していなければ制限のまま（止めることが抜け道にならない）"""
    _habit(gated, "SPI", "10:00", "10:30")
    gate.ensure_gate_defaults(gated)
    _focus(gated, "SPI", at(10, 0).timestamp())
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 5, "A")
    whole = presence.credited_seconds(gated, [(at(10, 0).timestamp(), at(10, 10).timestamp())])["2026-12-01"]
    ts = at_time(at(10, 10, 30)).timestamp()
    autotimer.note_pc(False, False, now_ts=ts)
    widget_api.autotimer_tick(ts)
    assert crud.study_minutes(gated, "2026-12-01") <= presence.sec_to_min(whole["credited"])
    assert gate.gate_state(gated)["tasks_done"] is False
    assert quota.completion(gated, quota.habit_items(gated)[0].id, "2026-12-01") is None or \
        quota.completion(gated, quota.habit_items(gated)[0].id, "2026-12-01").level != "full"


def test_widget_api_away_stop_command_and_last_stop(gated, at_time):
    ts = at_time(at(10, 9, 30)).timestamp()
    widget_running(ts, task="数学", started=at(10, 0).timestamp())
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 3, "A")
    autotimer.note_pc(False, False, now_ts=ts)
    widget_api.autotimer_tick(ts)
    cmd = widget_api.widget.take_command(ts)
    assert cmd == {"stop": True, "record_reason": "席を離れた", "cut_at": at(10, 5).timestamp(), "resume": True}
    widget_api.widget.update(schemas.WidgetPing(running=False, sent_at=ts + 1), ts + 1)
    last = widget_api.widget_status()["last_stop"]
    assert last["source"] == "widget" and last["task"] == "数学" and last["at_hm"] == "10:05"
