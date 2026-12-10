"""統合（2026-12-01）：第1・2弾（数える分・二重に数えない・手のタイマーの離席）と第3弾（スマホとのやり取り）が
合わさって初めて出ることを確かめる。

- 席を離れて本体が止めたことが、スマホのページ（pc_timer.stopped_by）とスマホのホーム（widget/status.last_stop）に伝わる
- スマホの停止の合図と離席での停止がほぼ同時：本体の止める指示（離れた時刻まで）を置き換えない・記録は1回・合図は残らない
- 合図が届く前に離席で止まっていた：「すでに止めていました」と記録の数を返す
- 止めた結果（計測／数えた）は、止めた後に書いたその記録の数＝第1弾の内訳と同じ（同じ時間の別の記録を混ぜない）
- 409 で始められなかった開始の理由（スマホのホームからの開始・集中モード）
作りものの Apps Script（test_phone_link.FakeGas）とインメモリ SQLite だけを使う（実際の Apps Script は呼ばない）。
"""
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app import crud, focus_api, gcal_sync, models, remote_api, schemas, widget_api, widget_sessions
from app.services import autotimer, presence

from .test_phone_link import FakeGas

DAY = datetime(2026, 12, 1)


def at(h, m=0, s=0):
    return DAY.replace(hour=h, minute=m, second=s)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, db):
    autotimer.reset_memory()
    gcal_sync.reset_phone_sync()
    monkeypatch.setattr(widget_api, "SessionLocal", sessionmaker(bind=db.get_bind(), autoflush=False))
    yield
    autotimer.reset_memory()
    gcal_sync.reset_phone_sync()


@pytest.fixture()
def gas(db, monkeypatch):
    crud.set_setting(db, "gas_url", "https://script.example.invalid/exec")
    crud.set_setting(db, "gas_token", "t")
    crud.set_setting(db, "gcal_enabled", True)
    db.commit()
    fake = FakeGas()
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    return fake


def minutes(db, start, n, state):
    for i in range(n):
        d, hm = presence._minute_key(start.timestamp() + 60 * i)
        row = db.get(models.PresenceMinute, (d, hm))
        if row is None:
            row = models.PresenceMinute(date=d, minute=hm, state=state, samples=30, detected=30, dark=0,
                                        liveness_ok=True)
            db.add(row)
        row.state = state
    db.commit()


def _widget_session(db, at_time, start, end, task="数学"):
    """小窓が start〜end に手のタイマーを動かしていた（ping の区間も記録）"""
    t = start.timestamp()
    while t <= end.timestamp():
        at_time(datetime.fromtimestamp(t))
        widget_api.widget_ping(schemas.WidgetPing(running=True, task=task, started_at=start.timestamp(),
                                                  elapsed_sec=int(t - start.timestamp()), sent_at=t,
                                                  features=["auto"]))
        t += 20


def _sync(db):
    return gcal_sync.phone_sync_once(db, widget_api.pc_timer_state, widget_api.pc_timer_stop)


def _record_from_widget(db, cmd, task="数学", started=None):
    """小窓が止める指示を受け取って、区切り（cut_at）までを POST /api/logs で記録する（小窓の stop_forced と同じ）"""
    end = cmd.get("cut_at") or widget_api.widget.started()
    mins = int((end - (started or widget_api.widget.started())) // 60)
    widget_api.widget.update(schemas.WidgetPing(running=False, sent_at=end + 600), end + 1)
    return focus_api.create_log(schemas.LogBody(content=task, minutes=mins, end_at=end), db)


def test_phone_stop_does_not_replace_away_stop_and_records_once(gated, gas, at_time):
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 4, "A")
    _widget_session(gated, at_time, at(10, 0), at(10, 9, 20))
    ts = at_time(at(10, 9, 30)).timestamp()
    autotimer.note_pc(False, False, now_ts=ts)
    widget_api.autotimer_tick(ts)                   # 離席で止める指示（10:05 まで）
    cid = gas.stop()                                # ほぼ同時にスマホで「■ ストップ」
    _sync(gated)
    cmd = widget_api.widget.take_command(ts)
    assert cmd["record_reason"] == "席を離れた" and cmd["cut_at"] == at(10, 5).timestamp()   # 置き換えていない
    r = _record_from_widget(gated, cmd, started=at(10, 0).timestamp())
    assert r["recorded_minutes"] == 5
    _sync(gated)
    ls = gas.sent[-1]["pc_timer"]["last_stop"]
    assert ls["cmd_id"] == cid and ls["state"] == "recorded"
    # 第1弾の内訳と同じ数（計測 ○分／数えた ○分）
    assert (ls["minutes"], ls["credited"]) == (r["counted"]["measured_min"], r["counted"]["credited_min"]) == (5, 5)
    assert gas.cmd is None                          # 合図は受け取りの返事で消えた（残らない）
    assert gated.query(models.ActivityLog).count() == 1   # 記録は1回だけ


def test_away_stop_reaches_phone_page_and_phone_home(gated, gas, at_time):
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 4, "A")
    _widget_session(gated, at_time, at(10, 0), at(10, 9, 20))
    ts = at_time(at(10, 9, 30)).timestamp()
    autotimer.note_pc(False, False, now_ts=ts)
    widget_api.autotimer_tick(ts)
    cmd = widget_api.widget.take_command(ts)
    _record_from_widget(gated, cmd, started=at(10, 0).timestamp())
    at_time(at(10, 10))
    _sync(gated)
    sb = gas.sent[-1]["pc_timer"]["stopped_by"]
    assert sb["reason"] == "席を離れた" and sb["at_hm"] == "10:05" and sb["task"] == "数学"
    assert (sb["counted"]["measured_min"], sb["counted"]["credited_min"]) == (5, 5)
    last = widget_api.widget_status()["last_stop"]      # スマホのホーム・アプリのホームが読む
    assert last["at_hm"] == "10:05" and last["counted"]["credited_min"] == 5


def test_phone_stop_after_away_stop_says_already_stopped(gated, gas, at_time):
    minutes(gated, at(10, 0), 5, "P")
    minutes(gated, at(10, 5), 4, "A")
    _widget_session(gated, at_time, at(10, 0), at(10, 9, 20))
    ts = at_time(at(10, 9, 30)).timestamp()
    autotimer.note_pc(False, False, now_ts=ts)
    widget_api.autotimer_tick(ts)
    _record_from_widget(gated, widget_api.widget.take_command(ts), started=at(10, 0).timestamp())
    at_time(at(10, 11))
    cid = gas.stop()                                 # 止まった後にスマホで押した
    _sync(gated)
    ls = gas.sent[-1]["pc_timer"].get("last_stop") or {}
    if not ls:
        _sync(gated)
        ls = gas.sent[-1]["pc_timer"]["last_stop"]
    assert ls["cmd_id"] == cid and ls["state"] == "already" and ls["at_hm"] == "10:05"
    assert (ls["minutes"], ls["credited"]) == (5, 5)
    assert gated.query(models.ActivityLog).count() == 1


def test_stop_result_ignores_other_records_written_meanwhile(gated, gas, at_time):
    """止めた後に、同じ時間の別の記録（集中モードなど）が入っても、止めた計測の数だけを返す"""
    minutes(gated, at(10, 0), 10, "P")
    _widget_session(gated, at_time, at(10, 0), at(10, 10))
    at_time(at(10, 10, 5))
    cid = gas.stop()
    _sync(gated)
    cmd = widget_api.widget.take_command(at(10, 10, 5).timestamp())
    assert cmd.get("stop") is True
    crud.add_log(gated, "2026-12-01 10:10:00", "勉強", "別の記録", "設定BGM", 30, credited_minutes=30)
    gated.commit()
    widget_api.widget.update(schemas.WidgetPing(running=False, sent_at=at(10, 10, 6).timestamp()),
                             at(10, 10, 6).timestamp())
    r = focus_api.create_log(schemas.LogBody(content="数学", minutes=10, end_at=at(10, 10, 5).timestamp()), gated)
    _sync(gated)
    ls = gas.sent[-1]["pc_timer"]["last_stop"]
    assert ls["cmd_id"] == cid and ls["state"] == "recorded"
    assert (ls["minutes"], ls["credited"]) == (r["counted"]["measured_min"], r["counted"]["credited_min"]) == (10, 10)


def test_remote_start_refused_during_focus_tells_reason(db, at_time):
    at_time(at(10, 5))
    crud.update_state(db, {"current_task": {"カテゴリ": "勉強", "タスク": "数学", "duration": 30},
                           "start_time": at(10, 0).timestamp(), "page": "active"})
    db.commit()
    with pytest.raises(HTTPException) as e:
        remote_api.remote_start(schemas.WidgetStart(task="英語"), db)
    assert e.value.status_code == 409 and "集中モードで「数学」を計測中" in e.value.detail
    assert widget_api.widget.start_failed() is None   # 指示を出していないので「失効」にもならない


def test_focus_refused_while_widget_runs_even_if_phone_page_shows_nothing(db, at_time):
    _widget_session(db, at_time, at(10, 0), at(10, 3))
    with pytest.raises(HTTPException) as e:
        focus_api.roulette_choose(schemas.ChooseBody(category="勉強", task="英語"), db)
    assert e.value.status_code == 409
    assert widget_sessions.observed_seconds(db, at(10, 3).timestamp()) > 0


# ---- 点検の指摘2：小窓が先に始まっていたら、集中モードを始めた時刻までの小窓の分は記録する（二重には数えない） ----
def test_widget_started_before_focus_records_until_focus_start(db, at_time):
    _widget_session(db, at_time, at(10, 0), at(10, 10))      # 小窓 10:00〜（本体は確かめている）
    widget_api.widget.reset()                                # 本体の再起動：小窓が止まっているように見える
    at_time(at(10, 10, 30))
    focus_api.roulette_choose(schemas.ChooseBody(category="勉強", task="英語"), db)   # 集中モード 10:10:30〜
    ts = at_time(at(10, 10, 40)).timestamp()
    widget_api.widget_ping(schemas.WidgetPing(running=True, task="数学", started_at=at(10, 0).timestamp(),
                                              elapsed_sec=640, sent_at=ts, features=["auto"]))
    cmd = widget_api.widget.take_command(ts)
    assert cmd["stop"] is True and cmd["cut_at"] == at(10, 10, 30).timestamp()
    r = _record_from_widget(db, cmd, started=at(10, 0).timestamp())
    assert r["recorded_minutes"] == 10
    at_time(at(10, 30, 30))
    focus_api.task_finish(db)
    logs = db.query(models.ActivityLog).order_by(models.ActivityLog.id).all()
    spans = [(datetime.strptime(x.date, "%Y-%m-%d %H:%M:%S").timestamp() - x.minutes * 60,
              datetime.strptime(x.date, "%Y-%m-%d %H:%M:%S").timestamp()) for x in logs]
    assert len(spans) == 2 and spans[0][1] <= spans[1][0]   # 重なりなし（同じ時間を二重に数えない）


def test_widget_started_after_focus_records_nothing(db, at_time):
    at_time(at(10, 0))
    focus_api.roulette_choose(schemas.ChooseBody(category="勉強", task="英語"), db)
    ts = at_time(at(10, 5)).timestamp()
    widget_api.widget_ping(schemas.WidgetPing(running=True, task="数学", started_at=ts - 30, elapsed_sec=30, sent_at=ts,
                                              features=["auto"]))
    cmd = widget_api.widget.take_command(ts)
    assert cmd["cut_at"] == pytest.approx(ts - 30)   # 小窓の開始の時刻まで＝0分
