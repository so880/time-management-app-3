"""📏 「数える分（席にいた時間）」の見せ方のテスト（2026-12-01：205分計測して6分しか数えられなかった日に、
数えていないことと理由がどの画面にも出ていなかった件）。

数え方（1分の判定・数えるかの決まり）は変えていないことも確かめる：どの画面の数も
presence.credited_seconds（記録の credited_minutes と同じ）と同じ出どころになる。
場合分け：計測中／止めた後／試運転の日／在席判定オフの日／カメラ停止の時間帯／0時またぎ／記録の内訳。
インメモリ SQLite と作りもののサンプルだけを使う（実データ・実カメラには触れない）。
"""
from datetime import datetime, time as dtime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from app import clock, crud, focus_api, life_stats, models, schemas, sessions, widget_api, widget_sessions
from app.services import counting, presence

from .test_presence import _at, _feed, _gate, _samples


def _trial(db):
    """在席判定オン・試運転（本番になる日がまだ先）"""
    crud.set_setting(db, presence.KEY_ENABLED, True)
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": "2999-01-01", "stop_from": "", "calibrated_at": ""})
    db.commit()


def _interview(db, day=None):
    """今日 12:00〜12:10 の面接（前後60分＝11:00〜13:10 はカメラ停止）"""
    db.add(models.LifeEvent(date=day or clock.today_str(), start="12:00", end="12:10", title="A社 面接",
                            category="就活"))
    db.commit()


def _ts(h, m=0, s=0, day=None):
    return _at(h, m, s, day).timestamp()


def _today_case(db, at_time):
    """2026-12-01 の件：11:01〜14:26（205分）。11:01〜13:09 は面接の前後でカメラ停止（サンプル無し）、
    13:10〜14:19 は席にいない（A）、14:20〜14:25 は席にいた（P）"""
    _gate(db)
    db.commit()
    _interview(db)
    _feed(db, _samples(_at(13, 10), 70, ratio=0.0, per_min=20) + _samples(_at(14, 20), 6, per_min=20),
          at_time, chunk=10)


# ---------- 止めた後：計測 ○分のうち数えた ○分・数えなかった内訳 ----------
def test_summary_of_the_reported_day_splits_camera_off_and_away(db, at_time):
    _today_case(db, at_time)
    end = at_time(_at(14, 26))
    rec = sessions.record_session(db, category="勉強", content="就活", minutes=205, end_ts=end.timestamp(),
                                  intervals=[(_ts(11, 1), _ts(14, 26))], now=end)
    assert rec.credited == 6   # 数え方は変えていない（席にいた 6 分だけ）
    s = counting.summary(db, rec.intervals, rec.minutes, rec.credited)
    assert s["measured_min"] == 205 and s["credited_min"] == 6 and s["uncounted_min"] == 199
    assert [(x["code"], x["minutes"]) for x in s["uncounted"]] == [("camera_off", 129), ("away", 70)]
    assert sum(x["minutes"] for x in s["uncounted"]) == s["uncounted_min"]
    assert s["text"] == "計測 205分のうち、数えたのは 6分。数えなかった内訳：カメラ停止 129分・席にいない 70分"


def test_summary_when_everything_counted_and_no_camera_reason(db, at_time):
    _gate(db)
    db.commit()
    _feed(db, _samples(_at(10), 20, per_min=20), at_time, chunk=10)
    at_time(_at(10, 30))
    full = counting.summary(db, [(_ts(10), _ts(10, 20))], 20, 20)
    assert full["uncounted"] == [] and full["text"] == "計測 20分をすべて数えました"
    # 10:20〜10:30 はサンプルが無く、カメラ停止の時間でもない → カメラが使えない
    part = counting.summary(db, [(_ts(10), _ts(10, 30))], 30, 20)
    assert [(x["code"], x["minutes"]) for x in part["uncounted"]] == [("no_camera", 10)]


def test_split_minutes_keeps_the_total():
    assert counting.split_minutes(7, {"away": 100.0, "dark": 100.0, "no_camera": 100.0}) in (
        {"away": 3, "dark": 2, "no_camera": 2}, {"away": 2, "dark": 3, "no_camera": 2},
        {"away": 2, "dark": 2, "no_camera": 3})
    assert sum(counting.split_minutes(7, {"away": 100.0, "dark": 100.0, "no_camera": 100.0}).values()) == 7
    assert counting.split_minutes(1, {}) == {"other": 1}   # 秒の切り捨ての差だけ
    assert counting.split_minutes(0, {"away": 60.0}) == {}


def test_post_logs_returns_counted_summary(db, at_time):
    _gate(db)
    db.commit()
    _feed(db, _samples(_at(10), 10, per_min=20) + _samples(_at(10, 10), 10, ratio=0.0, per_min=20), at_time,
          chunk=10)
    t = _ts(10)
    while t <= _ts(10, 20):   # 小窓が 10:00〜10:20 に 20 秒ごとに ping を送っていた
        widget_sessions.observe(db, "数学", now=t)
        t += 20
    db.commit()
    at_time(_at(10, 20, 1))
    r = focus_api.create_log(schemas.LogBody(content="数学", minutes=20, end_at=_ts(10, 20)), db)
    assert r["recorded_minutes"] == 20 and r["credited_minutes"] == 10
    assert r["counted"]["credited_min"] == 10
    assert [(x["code"], x["minutes"]) for x in r["counted"]["uncounted"]] == [("away", 10)]


def test_task_finish_puts_counted_summary_into_review(db, at_time):
    _today_case(db, at_time)
    crud.update_state(db, {"current_task": {"カテゴリ": "勉強", "タスク": "就活", "duration": 30},
                           "start_time": _ts(11, 1), "page": "active"})
    db.commit()
    at_time(_at(14, 26))
    st = focus_api.task_finish(db)
    c = st["pending_review"]["counted"]
    assert st["pending_review"]["em"] == 205 and c["credited_min"] == 6
    assert c["uncounted"][0]["code"] == "camera_off"


# ---------- 計測中：計測 ○分／数えた ○分・いま数えているか ----------
def test_live_while_away_after_camera_off(db, at_time):
    _today_case(db, at_time)
    now = at_time(_at(13, 40, 30)).timestamp()
    presence.note_monitor({"monitor": True, "reason": "work", "label": "監視中"})
    lv = counting.live_view(db, [(_ts(11, 1), now)], now)
    assert lv["gating"] is True and lv["counting"] is False and lv["reason"] == "away"
    assert lv["since_min"] == 30   # 13:10〜13:39（判定の出そろった分）が続けて席にいない
    assert lv["message"] == "席にいない（30分前から）・今は数えていません"
    assert lv["credited_min"] == 0 and lv["measured_min"] == 159
    # 数える分は記録のときと同じ出どころ（presence.credited_seconds）
    same = presence.credited_seconds(db, [(_ts(11, 1), now)])[clock.today_str()]
    assert lv["credited_min"] == presence.sec_to_min(same["credited"])


def test_live_during_camera_off_window_says_so_immediately(db, at_time):
    _gate(db)
    db.commit()
    _interview(db)
    now = at_time(_at(11, 30, 20)).timestamp()
    presence.note_monitor({"monitor": False, "reason": "camera_off", "label": "カメラ停止（面接の前後60分：A社 面接）"})
    lv = counting.live_view(db, [(_ts(11, 1), now)], now)
    assert lv["counting"] is False and lv["reason"] == "camera_off"
    assert lv["since_min"] == 29 and "カメラ停止" in lv["message"] and "面接" in lv["detail"]
    assert lv["uncounted"][0]["code"] == "camera_off"


def test_live_short_absence_hint_and_back_to_counting(db, at_time):
    _gate(db)
    db.commit()
    _feed(db, _samples(_at(10), 10, per_min=20) + _samples(_at(10, 10), 1, ratio=0.0, per_min=20), at_time,
          chunk=10)
    now = at_time(_at(10, 11, 20)).timestamp()
    presence.note_monitor({"monitor": True, "reason": "work", "label": "監視中"})
    lv = counting.live_view(db, [(_ts(10), now)], now)
    assert lv["counting"] is False and lv["since_min"] == 1 and "2分以内に席に戻れば" in lv["hint"]
    # 席に戻った（10:11 P）→ 10:10 の A も数える（数え方は presence のまま）
    _feed(db, _samples(_at(10, 11), 1, per_min=20), at_time, chunk=10)
    now = at_time(_at(10, 12, 20)).timestamp()
    lv = counting.live_view(db, [(_ts(10), now)], now)
    assert lv["counting"] is True and lv["message"] == "" and lv["credited_min"] == 12


def test_live_camera_unavailable_is_immediate(db, at_time):
    _gate(db)
    db.commit()
    _feed(db, _samples(_at(10), 5, per_min=20), at_time, chunk=10)
    now = at_time(_at(10, 7)).timestamp()   # 最後のサンプルから約2分：カメラが使えない
    presence.note_monitor({"monitor": True, "reason": "work", "label": "監視中"})
    lv = counting.live_view(db, [(_ts(10), now)], now)
    assert lv["counting"] is False and lv["reason"] == "no_camera" and "接続" in lv["hint"]


@pytest.mark.parametrize("mode", ["trial", "off"])
def test_live_on_trial_or_off_day_counts_measured(db, at_time, mode):
    if mode == "trial":
        _trial(db)
    _feed(db, _samples(_at(10), 10, ratio=0.0, per_min=20), at_time, chunk=10)   # 席にいない
    now = at_time(_at(10, 10, 30)).timestamp()
    lv = counting.live_view(db, [(_ts(10), now)], now)
    assert lv["gating"] is False and lv["mode"] == mode
    assert lv["counting"] is True and lv["message"] == ""
    assert lv["credited_min"] == lv["measured_min"] == 10


def test_live_across_midnight_splits_today(db, at_time):
    _gate(db)
    db.commit()
    today = clock.today()
    yday = today - timedelta(days=1)
    _feed(db, _samples(datetime.combine(yday, dtime(23, 50)), 10, per_min=20)
          + _samples(datetime.combine(today, dtime(0, 0)), 10, per_min=20), at_time, chunk=10)
    now = at_time(datetime.combine(today, dtime(0, 10, 30))).timestamp()
    lv = counting.live_view(db, [(datetime.combine(yday, dtime(23, 50)).timestamp(), now)], now)
    assert lv["credited_min"] == 20 and lv["credited_today_min"] == 10 and lv["measured_today_min"] == 10


# ---------- 計測中の API（/api/timer/live）と小窓の ping ----------
def test_timer_live_endpoint_for_focus_mode_and_idle(db, client, at_time):
    assert client.get("/api/timer/live").json() == {"running": False}
    _today_case(db, at_time)
    crud.update_state(db, {"current_task": {"カテゴリ": "勉強", "タスク": "就活", "duration": 30},
                           "start_time": _ts(11, 1), "page": "active"})
    db.commit()
    at_time(_at(14, 26))
    r = client.get("/api/timer/live").json()
    assert r["running"] is True and r["source"] == "app" and r["credited_min"] == 6 and r["measured_min"] == 205


def test_widget_ping_returns_live_and_streak_warning(db, monkeypatch, at_time):
    """小窓の橙の注意は、最後の1サンプルではなく「続けて数えていない長さ」で出す"""
    monkeypatch.setattr(widget_api, "SessionLocal", sessionmaker(bind=db.get_bind(), autoflush=False))
    _gate(db)
    db.commit()
    _feed(db, _samples(_at(10), 5, per_min=20) + _samples(_at(10, 5), 5, ratio=0.0, per_min=20), at_time,
          chunk=10)
    start = _ts(10)
    t = start
    while t <= _ts(10, 10, 20):
        at_time(datetime.fromtimestamp(t))
        widget_api.widget_ping(schemas.WidgetPing(running=True, task="数学", started_at=start, elapsed_sec=int(t - start),
                                                  sent_at=t))
        t += 20
    # 最後のサンプルにだけ顔がある：注意は消えない（判定の出そろった分で決める）
    presence.record_samples(db, [{"ts": _ts(10, 10, 19), "score": 0.9, "brightness": 100}], _ts(10, 10, 20))
    db.commit()
    presence.note_monitor({"monitor": True, "reason": "work", "label": "監視中"})
    r = widget_api.widget_ping(schemas.WidgetPing(running=True, task="数学", started_at=start, elapsed_sec=620,
                                                  sent_at=_ts(10, 10, 20)))
    assert r["live"]["source"] == "widget" and r["live"]["credited_min"] == 5
    assert r["presence_warn"] == "席にいない・5分前から数えていません"
    assert r["live"]["message"] == "席にいない（5分前から）・今は数えていません"


# ---------- 画面ごとの勉強時間を「数える分」にそろえる・習慣の達成率は完了だけ ----------
def _logs_two_days(db):
    today = clock.today()
    yday = (today - timedelta(days=1)).isoformat()
    crud.add_log(db, f"{yday} 10:00:00", "勉強", "数学", minutes=60, credited_minutes=20)
    crud.add_log(db, f"{today.isoformat()} 10:00:00", "勉強", "英語", minutes=30, credited_minutes=30)
    crud.add_log(db, f"{today.isoformat()} 11:00:00", "勉強", "古い記録", minutes=10)   # 列を足す前：計測のまま
    db.commit()
    return yday, today.isoformat()


def test_stats_recent_uses_counted_minutes_and_full_only_habit_rate(db):
    crud.set_setting(db, "todo_v1_migrated", True)
    yday, today = _logs_two_days(db)
    a = models.TodoItem(kind="habit", title="SPI", weekdays="0,1,2,3,4,5,6", start="09:00", end="09:30",
                        enabled=True, created="2026-01-01 00:00:00")
    b = models.TodoItem(kind="habit", title="英語", weekdays="0,1,2,3,4,5,6", start="10:00", end="10:30",
                        enabled=True, created="2026-01-01 00:00:00")
    db.add_all([a, b])
    db.commit()
    db.add_all([models.TodoCompletion(item_id=a.id, date=today, level="full", at="09:30"),
                models.TodoCompletion(item_id=b.id, date=today, level="min", at="10:30")])   # 着手
    db.commit()
    rows = {r["date"]: r for r in life_stats.stats_recent(2, db)}
    assert rows[yday]["study_min"] == 20 and rows[yday]["study_measured_min"] == 60
    assert rows[today]["study_min"] == 40 == crud.study_minutes(db, today)   # ホームの「今日」と同じ
    assert rows[today]["study_measured_min"] == 40
    assert rows[today]["habit_done"] == 1 and rows[today]["habit_rate"] == 50   # 着手は数えない


def test_day_week_and_averages_use_counted_minutes(db):
    yday, today = _logs_two_days(db)
    s = life_stats.day_summary(yday, db)
    assert s["today"]["study_minutes"] == 20 and s["today"]["study_measured_minutes"] == 60
    assert s["today"]["categories"]["勉強"] == 60   # 時間の使い方は計測した分のまま
    w = life_stats.week_summary(today, db)
    assert w["study_total"] == sum(d["study_minutes"] for d in w["days"])
    assert w["study_measured_total"] >= w["study_total"]
    avg = life_stats.study_averages(7, db)
    total = sum(x["avg"] for x in avg["weekday"])
    assert total == 20 + 40 and sum(x["measured_avg"] for x in avg["weekday"]) == 60 + 40


def test_logs_carry_counted_minutes_for_week_bars(db):
    _logs_two_days(db)
    got = {r["内容"]: r["数える分"] for r in crud.get_logs(db)}
    assert got == {"数学": 20, "英語": 30, "古い記録": 10}
