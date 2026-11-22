"""📷 勉強ではない状態の判定（2026-11-11 依頼者の承認）のテスト。インメモリ SQLite。本物のカメラ・モデルは使わない
（数値は作りもの）。

確かめること（依頼者の指定を含む）
- タイマーが止まっている間は判定しない（記録もしない）
- 記録だけの段階では数え方が変わらない（presence_minutes に X を書かない・記録の数える分も同じ）
- 本番で「勉強ではない」の分は数えられない（X の分。在席判定がオフ・試運転の日でも）
- 本番から戻す・しきい値を甘くする操作は、制限中は 423（そうでなければ翌日から）
- 迷う場合（数値が足りない・基準が無い・条件が1つでも欠ける・サンプルが少ない分）は勉強として扱う
"""
from datetime import datetime, time as dtime

import pytest
from fastapi.testclient import TestClient

from app import clock, crud, main, models, policy, sessions, worker_secret
from app.database import get_db
from app.services import activity, presence, quota

WORKER_HEADERS = {worker_secret.HEADER: "test-worker-secret"}   # conftest が入れる合言葉

BASE = {"face_w": 0.2, "shoulder_w": 0.4, "head_pitch": 0.1, "head_drop": 0.8, "face_cy": 0.4}
TH = {"phone_score": 0.6, "pitch_down": 0.15, "face_ratio": 0.8, "shoulder_ratio": 0.85,
      "pitch_up": None, "drop_delta": None}


def _at(h, m=0, s=0):
    return datetime.combine(clock.today(), dtime(h, m, s))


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


def study(**kw):
    return {"face_score": 0.9, "face_w": 0.2, "face_cx": 0.5, "face_cy": 0.4, "pose_score": 0.95, "shoulder_w": 0.4,
            "shoulder_cy": 0.8, "head_pitch": 0.1, "head_drop": 0.8, "hands": 0, "phone_score": 0.0,
            "phone_hand": False, "idle_sec": 0.5, **kw}


def phone(**kw):
    return study(**{"head_pitch": 0.4, "phone_score": 0.9, "phone_hand": True, "hands": 1, "idle_sec": 30.0, **kw})


def notes(**kw):
    """ノートを見て下を向いている（スマホは無い・操作も無い）"""
    return study(**{"head_pitch": 0.45, "idle_sec": 60.0, **kw})


def recline(**kw):
    return study(**{"face_w": 0.12, "shoulder_w": 0.28, "head_pitch": -0.1, **kw})


def _setup(db, stage="record", th=None, base=BASE):
    crud.set_setting(db, activity.KEY_STAGE, stage)
    crud.set_setting(db, activity.KEY_THRESHOLDS, {"value": {**(th or TH), "baseline": base}, "since": "", "prev": None})
    db.commit()


def _camera_ok(now_ts):
    presence._monitor.update({"at": now_ts, "state": {"monitor": True, "camera_ok": True, "reason": "work"}})


def _feed(db, start: datetime, minutes: int, make, at_time, timer=True, eval_label=""):
    """start から minutes 分、2秒ごとのサンプルを 10 秒ずつ送る"""
    if timer:
        activity.note_timer(True, start.timestamp() - 1, start.timestamp())
    events = []
    total = minutes * 30
    for i in range(0, total, 5):
        batch = [{"ts": start.timestamp() + (i + k) * 2, **make()} for k in range(5) if i + k < total]
        now = at_time(datetime.fromtimestamp(batch[-1]["ts"] + 0.5))
        _camera_ok(now.timestamp())
        if timer:
            activity.note_timer(True, start.timestamp() - 1, now.timestamp())
        if eval_label:
            activity.set_eval_label(eval_label, now.timestamp())
        events += activity.record_samples(db, batch, now.timestamp())["events"]
    db.commit()
    return events


def _finish(db, at_time, when: datetime):
    """分が終わって DECIDE_DELAY_SEC たってからの判定"""
    now = at_time(when)
    ev = activity.decide(db, now.timestamp())
    db.commit()
    return ev


def _restrict(db):
    crud.set_setting(db, "todo_v1_migrated", True)
    db.add(models.TodoItem(kind="habit", title="英語", weekdays="0,1,2,3,4,5,6", start="", end="", enabled=True,
                           created="2026-01-01 00:00:00"))
    db.commit()


# ---------- 判定の式（policy） ----------
def test_phone_needs_all_four_conditions():
    assert policy.activity_phone_sample(phone(), TH, BASE) is True
    assert policy.activity_phone_sample(phone(phone_score=0.55), TH, BASE) is False      # 1. 確からしさが低い
    assert policy.activity_phone_sample(phone(phone_hand=False), TH, BASE) is False      # 2. 手と重ならない
    assert policy.activity_phone_sample(phone(head_pitch=0.2), TH, BASE) is False        # 3. 下を向いていない
    assert policy.activity_phone_sample(phone(idle_sec=3.0), TH, BASE) is False          # 4. キーボード・マウスを操作中
    assert policy.activity_phone_sample(notes(), TH, BASE) is False                      # ノートを見て下を向く＝勉強


def test_doubt_counts_as_study():
    # 数値が欠ける・基準が無い・しきい値が無い → 勉強の側
    for missing in ("phone_score", "head_pitch", "idle_sec"):
        assert policy.activity_phone_sample(phone(**{missing: None}), TH, BASE) is False
    assert policy.activity_phone_sample(phone(phone_hand=None), TH, BASE) is False
    assert policy.activity_phone_sample(phone(), TH, None) is False
    assert policy.activity_phone_sample(phone(), {**TH, "phone_score": None}, BASE) is False
    assert policy.activity_recline_sample(recline(face_w=None), TH, BASE) is False
    assert policy.activity_recline_sample(recline(), {**TH, "face_ratio": None}, BASE) is False
    assert policy.activity_recline_sample(recline(), TH, {**BASE, "shoulder_w": None}) is False
    # サンプルが少ない分は判定しない（スマホが全部でも）
    assert policy.activity_verdicts([(1, 14, 14, 0)]) == [""]


def test_recline_relative_to_baseline_and_optional_conditions():
    assert policy.activity_recline_sample(recline(), TH, BASE) is True
    assert policy.activity_recline_sample(study(), TH, BASE) is False
    assert policy.activity_recline_sample(recline(shoulder_w=0.38), TH, BASE) is False   # 肩幅が変わらない
    # 頭の角度の条件を使う設定：上を向いていなければ当てはまらない
    th = {**TH, "pitch_up": 0.1}
    assert policy.activity_recline_sample(recline(head_pitch=-0.1), th, BASE) is True
    assert policy.activity_recline_sample(recline(head_pitch=0.05), th, BASE) is False


def test_minute_ratio_and_recline_run():
    v = policy.activity_verdicts([(1, 30, 21, 0), (2, 30, 20, 0)])
    assert v == ["phone", ""]                                      # 7割以上だけ
    run2 = [(10, 30, 0, 30), (11, 30, 0, 30), (13, 30, 0, 30)]     # 続いていない
    assert policy.activity_verdicts(run2) == ["", "", ""]
    run3 = [(10, 30, 0, 30), (11, 30, 0, 24), (12, 30, 0, 30)]
    assert policy.activity_verdicts(run3) == ["recline"] * 3
    assert policy.activity_verdicts([(10, 30, 0, 30), (11, 30, 0, 23), (12, 30, 0, 30)]) == [""] * 3   # 8割未満で切れる


def test_threshold_looser():
    assert policy.activity_threshold_looser(TH, {**TH, "phone_score": 0.7}) is True
    assert policy.activity_threshold_looser(TH, {**TH, "phone_score": 0.5}) is False
    assert policy.activity_threshold_looser(TH, {**TH, "face_ratio": 0.7}) is True
    assert policy.activity_threshold_looser(TH, {**TH, "face_ratio": 0.9}) is False
    assert policy.activity_threshold_looser(TH, {**TH, "phone_score": None}) is True     # スマホの判定をやめる
    assert policy.activity_threshold_looser(TH, {**TH, "pitch_up": 0.1}) is True         # 条件を足す＝出にくい
    assert policy.activity_threshold_looser({**TH, "pitch_up": 0.1}, TH) is False


def test_worker_gates_never_hide_a_judgement():
    """ワーカーが重いモデルを間引く条件は、しきい値の設定できる範囲より必ずゆるい（間引いても判定は変わらない）"""
    assert policy.ACTIVITY_PITCH_GATE <= policy.ACTIVITY_THRESHOLD_RANGES["pitch_down"][0]
    assert policy.ACTIVITY_PHONE_GATE_SCORE <= policy.ACTIVITY_THRESHOLD_RANGES["phone_score"][0]


# ---------- タイマーの間だけ ----------
def test_no_samples_or_judgement_while_timer_stopped(db, at_time):
    _setup(db, "on")
    activity.note_timer(False, None, _at(10).timestamp())
    _feed(db, _at(10), 3, phone, at_time, timer=False)
    assert _finish(db, at_time, _at(10, 4)) == []
    assert db.query(models.ActivitySample).count() == 0
    assert presence.day_rows(db, clock.today_str()) == {}
    assert activity.wanted(crud.get_all_settings(db), _at(10, 4).timestamp())["active"] is False


def test_samples_after_stop_are_not_judged(db, at_time):
    _setup(db, "record")
    _feed(db, _at(10), 1, study, at_time)
    activity.note_timer(False, None, _at(10, 1).timestamp())   # 止めた
    _feed(db, _at(10, 1, 2), 2, phone, at_time, timer=False)
    assert _finish(db, at_time, _at(10, 4)) == []
    assert {r.cand for r in db.query(models.ActivitySample)} == {""}


def test_eval_stage_never_judges_timer(db, at_time):
    _setup(db, "eval")
    _feed(db, _at(10), 2, phone, at_time)
    assert _finish(db, at_time, _at(10, 3)) == []
    assert db.query(models.ActivitySample).count() == 0


def test_camera_not_allowed_time_is_not_recorded(db, at_time):
    _setup(db, "record")
    activity.note_timer(True, _at(10).timestamp(), _at(10).timestamp())
    now = at_time(_at(10, 0, 10))
    presence._monitor.update({"at": now.timestamp(), "state": {"monitor": False, "camera_ok": False, "reason": "class"}})
    r = activity.record_samples(db, [{"ts": _at(10).timestamp() + 2 * k, **phone()} for k in range(5)], now.timestamp())
    assert r["accepted"] == 0


# ---------- 記録だけ ----------
def test_record_stage_judges_and_asks_but_does_not_change_counting(db, at_time):
    _setup(db, "record")
    _feed(db, _at(10), 1, study, at_time)
    _feed(db, _at(10, 1), 1, phone, at_time)
    ev = _finish(db, at_time, _at(10, 2, 30))
    assert [(e["kind"], e["stage"]) for e in ev] == [("phone", "record")]
    n = activity.widget_notice(_at(10, 2, 31).timestamp())
    assert n["ask"] is True and n["block"] is False and n["id"] == ev[0]["id"]
    assert presence.day_rows(db, clock.today_str()) == {}            # X を書かない
    now = at_time(_at(10, 3))
    rec = sessions.record_session(db, category="勉強", content="数学", minutes=3, end_ts=now.timestamp(), now=now)
    assert rec.credited == 3                                         # 数え方は変わらない
    # 答えは記録するだけ
    assert activity.answer(db, ev[0]["id"], "no") > 0
    db.commit()
    assert activity.widget_notice(_at(10, 3, 1).timestamp()) is None
    evs = activity.events(db)
    assert evs[0]["answer"] == "no" and activity.accuracy(evs)["record"]["no"] == 1


def test_continuing_event_does_not_ask_again(db, at_time):
    _setup(db, "record")
    first = _feed(db, _at(10), 2, phone, at_time) + _finish(db, at_time, _at(10, 2, 30))
    assert len(first) == 1                                            # 10:00 と 10:01 で1つの出来事
    later = _feed(db, _at(10, 2), 1, phone, at_time) + _finish(db, at_time, _at(10, 3, 30))
    assert later == []                                                # 続き：新しいお知らせは出さない
    assert activity.events(db)[0]["minutes"] == 3


def test_notes_and_thinking_are_never_judged(db, at_time):
    _setup(db, "on")
    _feed(db, _at(10), 4, notes, at_time)
    _feed(db, _at(10, 4), 4, lambda: study(face_w=0.19, head_pitch=-0.05, idle_sec=90.0), at_time)   # 考え事
    assert _finish(db, at_time, _at(10, 9)) == []


# ---------- 本番 ----------
def test_on_stage_marks_not_study_and_stops_widget(db, at_time, client):
    _setup(db, "on")
    start = _at(10)
    at_time(start)
    client.post("/api/widget/ping", json={"running": True, "task": "数学", "elapsed_sec": 0,
                                          "started_at": start.timestamp() - 1, "sent_at": start.timestamp()})
    _feed(db, start, 1, study, at_time)
    _feed(db, _at(10, 1), 1, phone, at_time)
    at_time(_at(10, 2, 10))
    client.post("/api/widget/ping", json={"running": True, "task": "数学", "elapsed_sec": 130,
                                          "started_at": start.timestamp() - 1, "sent_at": _at(10, 2, 10).timestamp()})
    ev = _finish(db, at_time, _at(10, 2, 30))
    assert [(e["kind"], e["stage"]) for e in ev] == [("phone", "on")]
    rows = presence.day_rows(db, clock.today_str())
    assert rows["10:01"].state == "X" and "10:00" not in rows
    r = client.get("/api/widget/command?ack=0").json()
    assert r["stop"] is True and r["activity"]["block"] is True and r["activity"]["kind"] == "phone"
    # 止める指示は1回だけ（受け取ったら次は出さない）
    r2 = client.get(f"/api/widget/command?ack={r['id']}").json()
    assert "stop" not in r2 and r2["activity"]["block"] is True
    # 記録：X の分は数えない（在席判定はオフ＝ふだんはタイマーの分のまま数える日）
    now = at_time(_at(10, 3))
    rec = sessions.record_session(db, category="勉強", content="数学", minutes=3, end_ts=now.timestamp(), now=now,
                                  intervals=[(start.timestamp(), now.timestamp())])
    assert rec.minutes == 3 and rec.credited == 2
    db.commit()
    assert crud.study_minutes(db, clock.today_str()) == 2


def test_x_minutes_survive_late_presence_samples(db, at_time):
    """X の分に、在席のサンプルが後から届いても X のまま（数えない）"""
    presence.mark_not_study(db, clock.today_str(), ["10:01"])
    db.commit()
    now = at_time(_at(10, 1, 50))
    presence.record_samples(db, [{"ts": _at(10, 1).timestamp() + 2 * k, "score": 0.9, "faces": 1, "brightness": 100.0,
                                  "idle_sec": 0.0} for k in range(25)], now.timestamp())
    db.commit()
    assert presence.day_rows(db, clock.today_str())["10:01"].state == "X"
    crud.set_setting(db, "presence_enabled", True)
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": "2026-01-01", "stop_from": "", "calibrated_at": ""})
    out = presence.credited_seconds(db, [(_at(10, 1).timestamp(), _at(10, 2).timestamp())])
    assert out[clock.today_str()]["credited"] == 0 and out[clock.today_str()]["states"]["X"] == 1


def test_recline_needs_three_minutes(db, at_time):
    _setup(db, "on")
    _feed(db, _at(10), 2, recline, at_time)
    assert _finish(db, at_time, _at(10, 2, 30)) == []                 # 2分では出さない
    _feed(db, _at(10, 2), 1, recline, at_time)
    ev = _finish(db, at_time, _at(10, 3, 30))
    assert [e["kind"] for e in ev] == ["recline"] and len(ev[0]["minutes"]) == 3
    assert {m for m, r in presence.day_rows(db, clock.today_str()).items() if r.state == "X"} == {"10:00", "10:01", "10:02"}


# ---------- 弱める変更 ----------
def test_stage_back_from_on_is_423_while_restricted_and_next_day_otherwise(db, client):
    _setup(db, "on")
    _restrict(db)
    r = client.post("/api/activity/stage", json={"stage": "record"})
    assert r.status_code == 423
    assert activity.stage_info(crud.get_all_settings(db))["stage"] == "on"
    it = db.query(models.TodoItem).filter_by(title="英語").one()
    quota.mark_done(db, it.id, clock.today_str(), "full")
    db.commit()
    r = client.post("/api/activity/stage", json={"stage": "record"})
    assert r.status_code == 200 and r.json()["pending"] is True
    s = crud.get_all_settings(db)
    assert activity.stage_info(s)["stage"] == "on"                                  # 今日は本番のまま
    assert activity.stage_info(s, clock.shift_day(clock.today_str(), 1))["stage"] == "record"


def test_stage_on_only_from_record_and_needs_baseline(db, client):
    r = client.post("/api/activity/stage", json={"stage": "on"})
    assert r.status_code == 409                                                      # 基準が無い
    _setup(db, "eval")
    assert client.post("/api/activity/stage", json={"stage": "on"}).status_code == 409   # 記録だけを経ていない
    assert client.post("/api/activity/stage", json={"stage": "record"}).status_code == 200
    r = client.post("/api/activity/stage", json={"stage": "on"})
    assert r.status_code == 200 and r.json()["stage"]["stage"] == "on"


def test_looser_thresholds_in_on_stage_are_423_and_next_day():
    s = {activity.KEY_STAGE: "on",
         activity.KEY_THRESHOLDS: {"value": {**TH, "baseline": BASE}, "since": "", "prev": None}}
    v, looser = activity.thresholds_change(s, {"phone_score": 0.8}, today="2026-11-11")
    assert looser is True and v["since"] == "2026-11-12"
    assert activity.thresholds({**s, activity.KEY_THRESHOLDS: v}, "2026-11-11")["phone_score"] == 0.6
    assert activity.thresholds({**s, activity.KEY_THRESHOLDS: v}, "2026-11-12")["phone_score"] == 0.8
    v, looser = activity.thresholds_change(s, {"phone_score": 0.5}, today="2026-11-11")   # 厳しくする：すぐ
    assert looser is False and v["since"] == ""
    v, looser = activity.thresholds_change(s, {}, {**BASE, "face_w": 0.25}, today="2026-11-11")   # 基準の作り直し
    assert looser is True
    rec = {**s, activity.KEY_STAGE: "record"}
    assert activity.thresholds_change(rec, {"phone_score": 0.8}, today="2026-11-11")[1] is False   # 本番でなければすぐ


def test_apply_looser_suggestion_is_423_while_restricted(db, client, monkeypatch):
    _setup(db, "on")
    _restrict(db)
    monkeypatch.setattr(activity, "suggest", lambda _db, now=None: {"ok": True, "baseline": BASE,
                                                                     "thresholds": {**TH, "phone_score": 0.9}})
    assert client.post("/api/activity/thresholds/apply").status_code == 423
    monkeypatch.setattr(activity, "suggest", lambda _db, now=None: {"ok": True, "baseline": BASE,
                                                                     "thresholds": {**TH, "phone_score": 0.5}})
    assert client.post("/api/activity/thresholds/apply").status_code == 200       # 厳しくする：制限中でもよい


def test_settings_api_cannot_write_activity_keys(db, client):
    for key in activity.SETTING_KEYS:
        r = client.put("/api/settings", json={key: "eval"})
        assert r.status_code == 423


def test_answer_never_cancels_on_stage_judgement(db, at_time):
    _setup(db, "on")
    _feed(db, _at(10), 1, phone, at_time)
    ev = _finish(db, at_time, _at(10, 1, 30))
    activity.answer(db, ev[0]["id"], "no")
    db.commit()
    assert presence.day_rows(db, clock.today_str())["10:00"].state == "X"


# ---------- ワーカーの受け口 ----------
def test_worker_endpoints_need_secret(db, client, at_time):
    assert client.get("/api/activity/wanted").status_code == 403
    assert client.post("/api/activity/samples", json={"samples": []}).status_code == 403
    r = client.get("/api/activity/wanted", headers=WORKER_HEADERS)
    assert r.status_code == 200 and r.json()["active"] is False


def test_eval_label_records_without_timer_and_expires(db, client, at_time):
    _setup(db, "record")
    now = at_time(_at(9))
    assert client.post("/api/activity/eval", json={"label": "phone"}).json()["eval"]["label"] == "phone"
    assert activity.wanted(crud.get_all_settings(db), now.timestamp())["full"] is True
    _camera_ok(now.timestamp())
    r = client.post("/api/activity/samples", headers=WORKER_HEADERS,
                    json={"samples": [{"ts": now.timestamp() - 2 * k, **phone()} for k in range(3)]})
    assert r.json()["accepted"] == 3
    assert {(x.stage, x.label) for x in db.query(models.ActivitySample)} == {("eval", "phone")}
    assert client.post("/api/activity/eval", json={"label": "xxx"}).status_code == 422
    later = at_time(_at(9, 1))
    assert activity.eval_label(later.timestamp())["label"] == ""            # 画面が送らなくなったら止まる


# ---------- 評価：混同行列・しきい値の案 ----------
def _eval_data(db, at_time):
    _setup(db, "eval", th=dict(policy.ACTIVITY_THRESHOLDS_DEFAULT), base=None)
    _feed(db, _at(9), 8, study, at_time, timer=False, eval_label="screen")
    _feed(db, _at(9, 8), 4, notes, at_time, timer=False, eval_label="notes")
    _feed(db, _at(9, 12), 3, lambda: study(head_pitch=-0.05, idle_sec=60.0), at_time, timer=False, eval_label="think")
    _feed(db, _at(9, 15), 3, phone, at_time, timer=False, eval_label="phone")
    _feed(db, _at(9, 18), 4, recline, at_time, timer=False, eval_label="recline")


def test_report_and_suggestion_have_zero_study_false_positives(db, at_time):
    _eval_data(db, at_time)
    at_time(_at(9, 30))
    sug = activity.suggest(db)
    assert sug["ok"] is True
    assert sug["baseline"]["face_w"] == pytest.approx(0.2) and sug["baseline"]["head_pitch"] == pytest.approx(0.1)
    assert sug["summary"]["study_false"] == 0
    assert sug["summary"]["phone_found"] == 3 and sug["summary"]["recline_found"] == 4
    rep = activity.report(db, {**sug["thresholds"], "baseline": sug["baseline"]})
    assert rep["label_minutes"] == {"screen": 8, "notes": 4, "think": 3, "phone": 3, "recline": 4}
    assert rep["matrix"]["notes"] == {"study": 4, "phone": 0, "recline": 0}


def test_suggestion_has_margin_against_false_positives(db, at_time):
    """勉強の記録に「スマホらしさ 0.62 で手と重なり、下を向き、操作なし」の分があれば、それを判定しない値にし、
    さらに1段階ゆるめても判定しない値（余裕）を選ぶ"""
    _eval_data(db, at_time)
    _feed(db, _at(9, 22), 2, lambda: notes(phone_score=0.62, phone_hand=True), at_time, timer=False,
          eval_label="notes")
    at_time(_at(9, 30))
    sug = activity.suggest(db)
    assert sug["summary"]["study_false"] == 0
    assert sug["thresholds"]["phone_score"] >= 0.7   # 0.65 だと1段階ゆるめた 0.6 で誤検知が出る


def test_suggestion_needs_enough_study_minutes(db, at_time):
    _setup(db, "eval", th=dict(policy.ACTIVITY_THRESHOLDS_DEFAULT), base=None)
    _feed(db, _at(9), 3, study, at_time, timer=False, eval_label="screen")
    at_time(_at(9, 5))
    sug = activity.suggest(db)
    assert sug["ok"] is False and sug["thresholds"] is None


def test_cleanup_keeps_labeled_longer(db, at_time):
    old = clock.shift_day(clock.today_str(), -(policy.ACTIVITY_KEEP_DAYS + 1))
    db.add(models.ActivitySample(date=old, ts=1.0, stage="record", label=""))
    db.add(models.ActivitySample(date=old, ts=2.0, stage="eval", label="screen"))
    db.commit()
    activity.cleanup(db)
    db.commit()
    assert [r.label for r in db.query(models.ActivitySample)] == ["screen"]
