"""📷 Webカメラ在席判定（F22）と在席の確かめ（2026-11-10）のテスト。
インメモリSQLite＋一時フォルダ。実データ・実カメラには触れない（サンプル・画像は作りもの）。"""
import base64
import json
from datetime import datetime, time as dtime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import clock, crud, models, policy, presence_api, remote_access, sessions, todo_api
from app.services import gate, habit_options, presence, quota

from .conftest import WORKER_HEADERS



def _today():
    return clock.today_str()


def _habit(db, title="SPI", start="10:00", end="11:00"):
    wd = ",".join(str(i) for i in range(7))
    it = models.TodoItem(kind="habit", title=title, weekdays=wd, start=start, end=end, enabled=True,
                         # 登録日は固定の過去の日（今日から数えると、固定の日付を使うテストが日がたつと失敗するため）
                         created="2026-01-01 00:00:00")
    db.add(it)
    db.commit()
    return it


def _gate(db):
    """在席判定をオンにして、本番（席にいた分だけを数える）にする。試運転のテストは test_presence_trial.py"""
    crud.set_setting(db, "presence_enabled", True)
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": "2000-01-01", "stop_from": "", "calibrated_at": ""})


def _no_defaults(db):
    """テスト用：todo_today が既定のやることを入れないようにする"""
    crud.set_setting(db, "todo_v1_migrated", True)
    db.commit()


def _hid(db, title):
    """習慣の番号（habit_options のキー）"""
    return str(db.query(models.TodoItem).filter_by(kind="habit", title=title).one().id)


def _hitem(db, title):
    return db.query(models.TodoItem).filter_by(kind="habit", title=title).one()


def _at(h, m=0, s=0, day=None):
    d = day or clock.today()
    return datetime.combine(d, dtime(h, m, s))


def _samples(start: datetime, minutes: int, ratio: float = 1.0, brightness: float = 120.0, moving: bool = True,
             idle: float | None = 0.0, per_min: int = 30, score: float = 0.9):
    """作りもののサンプル（2秒ごと）。ratio＝顔ありの割合。moving＝顔の中心が少し動く（生きている人）"""
    out = []
    for m in range(minutes):
        for k in range(per_min):
            ts = start.timestamp() + m * 60 + k * (60 / per_min)
            face = (k % per_min) < round(per_min * ratio)
            jitter = ((m * per_min + k) % 7) * 2.0 if moving else 0.0
            out.append({"ts": ts, "score": score if face else 0.0, "faces": 1 if face else 0,
                        "brightness": brightness, "cx": 160 + jitter if face else None,
                        "cy": 100 + jitter / 2 if face else None,
                        "idle_sec": idle,
                        "detector": "yunet"})
    return out


def _feed(db, samples, at_time=None, chunk=5):
    """ワーカーと同じように約10秒ごとにまとめて送る（本体の時計はサンプルの時刻に合わせる）"""
    for i in range(0, len(samples), chunk):
        part = samples[i:i + chunk]
        now = datetime.fromtimestamp(part[-1]["ts"] + 0.5)
        if at_time:
            at_time(now)
        presence.record_samples(db, part, now.timestamp())
    db.commit()


# ---------- 1分の判定（policy） ----------
def test_minute_state_rules():
    assert policy.presence_minute_state(14, 14, 0) == "N"          # サンプル不足＝カメラが使えない
    assert policy.presence_minute_state(30, 15, 0) == "P"          # 半分以上
    assert policy.presence_minute_state(30, 14, 0) == "A"
    assert policy.presence_minute_state(30, 0, 15) == "D"          # 半分以上が暗い
    assert policy.presence_minute_state(30, 20, 14) == "P"


def test_credited_flags_allow_short_absence_inside_session_only():
    f = policy.presence_credited_flags
    assert f(list("PPAAPP")) == [True] * 6                         # 2分以下の A は前後が P なら数える
    assert f(list("PPAAAPP")) == [True, True, False, False, False, True, True]   # 3分は数えない
    assert f(list("AAPP")) == [False, False, True, True]           # 区間の始めの A は数えない
    assert f(list("PPAA")) == [True, True, False, False]           # 区間の終わりの A も
    assert f(list("PDAP")) == [True, False, False, True]           # D は続きを切る
    assert f(list("PNP")) == [True, False, True]
    assert f(list("PAP"), [True, True, False]) == [True, False, False]   # 写真の疑いの P は数えず、挟む側にもならない


def test_liveness_suspicious_needs_still_face_and_no_input():
    still = [(160.0, 100.0)] * 40
    moving = [(160.0 + (i % 7), 100.0) for i in range(40)]   # 標準偏差 2px
    assert policy.liveness_suspicious(still, no_input=True) is True
    assert policy.liveness_suspicious(still, no_input=False) is False
    assert policy.liveness_suspicious(moving, no_input=True) is False
    assert policy.liveness_suspicious(still[:5], no_input=True) is False   # 材料が足りない


# ---------- サンプルの受け取り（services/presence） ----------
def test_record_samples_counts_minutes(db, at_time):
    _gate(db)
    db.commit()
    s = _samples(_at(10), 1, ratio=0.5) + _samples(_at(10, 1), 1, ratio=0.4) \
        + _samples(_at(10, 2), 1, per_min=10) + _samples(_at(10, 3), 1, brightness=3.0)
    _feed(db, s, at_time)
    rows = presence.day_rows(db, _today())
    assert {m: r.state for m, r in rows.items()} == {"10:00": "P", "10:01": "A", "10:02": "N", "10:03": "D"}
    assert rows["10:00"].samples == 30 and rows["10:00"].detected == 15
    assert rows["10:03"].brightness_median == 3.0 and rows["10:03"].dark == 30


def test_record_samples_rejects_old_duplicate_and_excess(db):
    now = _at(10, 5).timestamp()
    old = [{"ts": now - 600, "score": 1.0, "brightness": 100}]
    assert presence.record_samples(db, old, now)["accepted"] == 0         # 古すぎる
    assert presence.record_samples(db, [{"ts": now + 30, "score": 1.0}], now)["accepted"] == 0   # 未来
    one = {"ts": now - 1, "score": 1.0, "brightness": 100}
    assert presence.record_samples(db, [one, dict(one)], now)["accepted"] == 1   # 同じ時刻の2回目は数えない
    many = [{"ts": now - 30 + i * 0.5, "score": 1.0, "brightness": 100} for i in range(59)]
    presence.record_samples(db, many, now)
    row = presence.day_rows(db, _today())["10:04"]
    assert row.samples <= presence.MAX_SAMPLES_PER_MIN                   # 1分の上限より多くは数えない


def test_thresholds_decide_detection(db, at_time):
    crud.set_setting(db, "presence_thresholds", {"score": {"value": 0.8, "since": "", "prev": 0.8}})
    db.commit()
    _feed(db, _samples(_at(10), 1, score=0.7), at_time)               # 0.7 は基準 0.8 に届かない
    assert presence.day_rows(db, _today())["10:00"].state == "A"


# ---------- タイマーの区間 ∩ 席にいた分 ----------
def test_credited_seconds_intersection_tolerance_and_unavailable(db, at_time):
    _gate(db)
    db.commit()
    # 10:00〜10:10 P、10:10〜10:12 不在（2分）、10:12〜10:20 P、10:20〜10:25 カメラが使えない（サンプルなし）
    s = _samples(_at(10), 10) + _samples(_at(10, 10), 2, ratio=0.0) + _samples(_at(10, 12), 8)
    _feed(db, s, at_time)
    at_time(_at(10, 30))
    got = presence.credited_seconds(db, [(_at(10).timestamp(), _at(10, 25).timestamp())])[_today()]
    assert got["measured"] == 25 * 60 and got["credited"] == 20 * 60   # 2分の不在は数える・N の5分は数えない
    assert got["states"]["N"] == 5 and got["states"]["A"] == 2
    # 計測の途中（区間の一部）だけ
    part = presence.credited_seconds(db, [(_at(10, 5, 30).timestamp(), _at(10, 8).timestamp())])[_today()]
    assert part["credited"] == 150


def test_presence_disabled_counts_timer_as_is(db, at_time):
    at_time(_at(10, 30))
    got = presence.credited_seconds(db, [(_at(10).timestamp(), _at(10, 25).timestamp())])[_today()]
    assert got["credited"] == 25 * 60


def test_record_session_writes_credited_and_study_goal_uses_it(db, at_time):
    _gate(db)
    db.commit()
    _feed(db, _samples(_at(10), 15), at_time)          # 15分だけ席にいた
    now = at_time(_at(10, 30))
    rec = sessions.record_session(db, category="勉強", content="数学", minutes=30, end_ts=now.timestamp(), now=now)
    db.commit()
    log = rec.logs[-1]
    assert log.minutes == 30 and log.credited_minutes == 15 and rec.credited == 15
    assert crud.study_minutes(db, _today()) == 15            # ゲームの勉強目標に数える分
    assert crud.study_measured_minutes(db, _today()) == 30   # 計測した分（表示用）
    st = gate.gate_state(db, now)
    assert st["study_minutes"] == 15 and st["study_measured_minutes"] == 30
    # この変更の前の記録（credited_minutes が NULL）は minutes のまま数える
    crud.add_log(db, _today() + " 09:00:00", "勉強", "英語", minutes=20)
    db.commit()
    assert crud.study_minutes(db, _today()) == 35


def test_gated_habit_needs_present_minutes_but_timer_only_habit_does_not(db, at_time):
    _no_defaults(db)
    _gate(db)
    _habit(db, title="SPI", start="10:00", end="10:30")
    _habit(db, title="筋トレ", start="10:00", end="10:30")
    db.commit()
    # 筋トレは画角外（翌日から有効の決まり → テストでは since を今日に）
    habit_options.set_habit_option(db, _hitem(db, "筋トレ"), True, 30, 30)
    opts = crud.get_all_settings(db)["habit_options"]
    opts[_hid(db, "筋トレ")]["since"] = _today()
    crud.set_setting(db, "habit_options", opts)
    db.commit()
    now = at_time(_at(10, 30))
    # カメラには誰も映っていない（不在のサンプル）
    _feed(db, _samples(_at(10), 30, ratio=0.0), at_time)
    now = at_time(_at(10, 30, 30))
    r1 = sessions.record_session(db, category="勉強", content="SPI", minutes=30, end_ts=_at(10, 30).timestamp(), now=now)
    r2 = sessions.record_session(db, category="勉強", content="筋トレ", minutes=30, end_ts=_at(10, 30).timestamp(), now=now)
    db.commit()
    assert r1.habit_level == "" and r1.credited == 0        # 30分計測しても席にいなければ完了（着手も）にならない
    assert r2.habit_level == "full"                          # 画角外はタイマーだけで数える
    h = {x["title"]: x for x in quota.todo_today(db, now)["habits"]}
    assert h["SPI"]["done_minutes"] == 0 and h["SPI"]["measured_minutes"] == 30 and h["SPI"]["timer_only"] is False
    assert h["筋トレ"]["done"] is True and h["筋トレ"]["timer_only"] is True


def test_gated_habit_completes_with_present_minutes(db, at_time):
    _no_defaults(db)
    _gate(db)
    it = _habit(db, title="SPI", start="10:00", end="10:20")
    db.commit()
    _feed(db, _samples(_at(10), 20), at_time)
    now = at_time(_at(10, 20, 30))
    rec = sessions.record_session(db, category="勉強", content="SPI", minutes=20, end_ts=_at(10, 20).timestamp(), now=now)
    db.commit()
    assert rec.habit_level == "full"
    assert quota.completion(db, it.id, _today()).level == "full"


def test_pending_credit_while_running(db, at_time):
    _no_defaults(db)
    _gate(db)
    _habit(db, title="SPI", start="10:00", end="10:20")
    db.commit()
    now = at_time(_at(10, 21))
    # 計測中の分：在席判定がオンなら、席にいた分（pending_credited）だけを数える
    assert quota.auto_complete_habit_by_study(db, "SPI", 20, now) == ""            # 渡されなければ 0
    assert quota.auto_complete_habit_by_study(db, "SPI", 20, now, pending_credited=19) == "min"
    assert quota.auto_complete_habit_by_study(db, "SPI", 20, now, pending_credited=20) == "full"
    _feed(db, _samples(_at(10), 20), at_time)
    at_time(_at(10, 21))
    assert presence.credited_minutes_for(db, _at(10).timestamp(), _at(10, 20).timestamp(), 20) == 20


def test_still_photo_without_input_is_not_credited(db, at_time):
    _gate(db)
    db.commit()
    # 10:00〜10:05：顔が全く動かず、操作も無い（写真の疑い）／10:05〜10:10：ふつうに動いている
    s = _samples(_at(10), 5, moving=False, idle=1.0) + _samples(_at(10, 5), 5, moving=True, idle=0.0)
    for x in s[: 5 * 30]:
        x["idle_sec"] = 600 + (x["ts"] - _at(10).timestamp())   # 区切りの前から操作が無い
    _feed(db, s, at_time)
    at_time(_at(10, 11))
    rows = presence.day_rows(db, _today())
    assert rows["10:02"].liveness_ok is False and rows["10:07"].liveness_ok is True
    got = presence.credited_seconds(db, [(_at(10).timestamp(), _at(10, 10).timestamp())])[_today()]
    assert got["credited"] == 5 * 60 and got["states"]["L"] == 5


def test_settled_window_is_not_rejudged_when_memory_forgets_its_first_part(db, at_time):
    """2026-11-25 の不具合：終わった5分の区切りの判定（写真の疑いなし）が、顔の位置の記録（メモリに15分）の前の方が
    消えた後に、残った後ろの方だけで判定し直されて「写真の疑い」に変わり、自動のタイマーが「席を離れた」で止まった"""
    _gate(db)
    db.commit()
    # 10:00〜10:05：操作は無いが、最初の2分は顔が動いている（区切り全体では写真の疑いではない）。後ろの3分は動かない
    first = _samples(_at(10), 2, moving=True) + _samples(_at(10, 2), 3, moving=False)
    for x in first:
        x["idle_sec"] = 600 + (x["ts"] - _at(10).timestamp())
    _feed(db, first + _samples(_at(10, 5), 5, moving=True, idle=0.0), at_time)   # その後もふつうに作業
    first_min = int(_at(10).timestamp() // 60)
    assert all(live for _m, _st, live in presence.minute_states(db, first_min, first_min + 4))
    # 10:10〜10:25：受け取るたびに、10:00〜10:05 の判定が変わっていないことを確かめる（以前は 10:16 ごろから変わった）
    for m in range(10, 25):
        _feed(db, _samples(_at(10, m), 1, moving=True, idle=0.0), at_time)
        states = presence.minute_states(db, first_min, first_min + 4)
        assert all(live for _m, _st, live in states), f"10:{m:02d} の受け取りの後に写真の疑いに変わった"


def test_still_face_with_keyboard_input_is_fine(db, at_time):
    _gate(db)
    db.commit()
    _feed(db, _samples(_at(10), 5, moving=False, idle=0.0), at_time)   # 動かないが、キー入力がある
    at_time(_at(10, 6))
    presence.evaluate_liveness(db)
    assert all(r.liveness_ok for r in presence.day_rows(db, _today()).values())


# ---------- 設定：弱める変更は制限中は 423・翌日から ----------
def _restrict(db):
    """今日の未完了の習慣を1つ作る（＝制限中）"""
    _no_defaults(db)
    _habit(db, title="英語", start="", end="")


def test_presence_settings_are_protected_from_settings_api(db):
    from app import gate_api
    for key, val in (("presence_enabled", False), ("presence_thresholds", {"score": {"value": 0.3}}),
                     ("presence_calibration", {}), ("camera_index", 3)):
        with pytest.raises(HTTPException) as e:
            gate_api.check_settings_change(db, {key: val})
        assert e.value.status_code == 423, key


def test_turning_presence_off_is_refused_while_restricted_and_applies_tomorrow(db, client):
    _gate(db)
    _restrict(db)
    r = client.post("/api/presence/config", json={"presence_enabled": False})
    assert r.status_code == 423
    assert presence.enabled_on(crud.get_all_settings(db)) is True
    # ノルマが終わった後：オフは翌日から
    quota.mark_done(db, _hitem(db, "英語").id, _today(), "full")
    db.commit()
    r = client.post("/api/presence/config", json={"presence_enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["enabled_pending"] is False
    tomorrow = clock.shift_day(_today(), 1)
    assert presence.enabled_on(crud.get_all_settings(db), tomorrow) is False
    # オンにするのはすぐ
    r = client.post("/api/presence/config", json={"presence_enabled": True})
    assert r.json()["enabled"] is True and r.json()["enabled_pending"] is None


def test_loosening_thresholds_refused_while_restricted_tightening_immediate(db, client):
    _restrict(db)
    assert client.post("/api/presence/thresholds", json={"score": 0.4}).status_code == 423
    r = client.post("/api/presence/thresholds", json={"score": 0.7, "dark": 20})
    assert r.status_code == 200 and r.json()["thresholds"]["score"] == 0.7 and r.json()["pending"] is False
    quota.mark_done(db, _hitem(db, "英語").id, _today(), "full")
    db.commit()
    r = client.post("/api/presence/thresholds", json={"score": 0.5})
    th = r.json()["thresholds"]
    assert r.json()["pending"] is True and th["score"] == 0.7 and th["score_pending"] == 0.5
    assert client.post("/api/presence/thresholds", json={"score": 0.1}).status_code == 422   # 範囲外


def test_timer_only_flags_refused_while_restricted_and_apply_tomorrow(db, client):
    _restrict(db)
    _habit(db, title="AI面接の練習", start="07:30", end="08:00")
    for body in ({"off_camera": True, "min_minutes": 20}, {"camera_off": True}, {"record_only": True}):
        r = client.put("/api/presence/habit_options", json={"title": "AI面接の練習", **body})
        assert r.status_code == 423, body
    quota.mark_done(db, _hitem(db, "英語").id, _today(), "full")
    quota.mark_done(db, _hitem(db, "AI面接の練習").id, _today(), "full")
    db.commit()
    r = client.put("/api/presence/habit_options", json={"title": "AI面接の練習", "camera_off": True})
    assert r.status_code == 200
    opt = habit_options.habit_option(db, _hitem(db, "AI面接の練習"))
    # カメラを開かないことはすぐ・タイマーだけで数えるのは翌日から
    assert opt["camera_off"] is True and opt["count_camera_off"] is False and opt["timer_only"] is False
    assert opt["pending"]["timer_only"] is True
    assert [w["source"] for w in presence_api.camera_off_windows(db, _today())] == ["habit"]
    tomorrow = clock.shift_day(_today(), 1)
    assert habit_options.timer_only(db, _hitem(db, "AI面接の練習"), tomorrow) is True


def test_off_camera_floor_and_stronger_change_is_immediate(db):
    _habit(db, title="筋トレ", start="07:00", end="08:00")
    with pytest.raises(HTTPException) as e:
        habit_options.set_habit_option(db, _hitem(db, "筋トレ"), True, 5, 60)
    assert e.value.status_code == 422
    habit_options.set_habit_option(db, _hitem(db, "筋トレ"), True, 30, 60)
    opts = crud.get_all_settings(db)["habit_options"]
    opts[_hid(db, "筋トレ")]["since"] = _today()
    crud.set_setting(db, "habit_options", opts)
    db.commit()
    res = habit_options.set_habit_option(db, _hitem(db, "筋トレ"), True, 45, 60)   # 長くする（強める）は即日
    assert res["min_minutes"] == 45 and res["timer_only"] is True and "pending" not in res
    res = habit_options.set_habit_option(db, _hitem(db, "筋トレ"), False, 0, 60)   # 画角外をやめるのも即日
    assert res["off_camera"] is False and res["timer_only"] is False


# ---------- ワーカーとの受け口：合言葉・遠くからは断る ----------
def test_ping_requires_worker_secret(db, client):
    _gate(db)
    db.commit()
    body = {"samples": [{"ts": clock.timestamp(), "score": 0.9, "faces": 1, "brightness": 100}]}
    assert client.post("/api/presence/ping", json=body).status_code == 403
    assert client.post("/api/presence/ping", json=body, headers={"X-FC-Worker-Secret": "x"}).status_code == 403
    r = client.post("/api/presence/ping", json=body, headers=WORKER_HEADERS)
    assert r.status_code == 200
    # 遠く（Tailscale 経由の見出し）からは合言葉があっても断る
    far = {**WORKER_HEADERS, "X-Forwarded-For": "100.64.0.9"}
    assert client.post("/api/presence/ping", json=body, headers=far).status_code == 403


def test_require_local_refuses_remote_even_without_middleware():
    class Req:
        headers = {"host": "127.0.0.1:8000", "tailscale-user-login": "me@example.com"}
    with pytest.raises(HTTPException) as e:
        remote_access.require_local(Req())
    assert e.value.status_code == 403


def test_worker_secret_file_is_written(tmp_path, monkeypatch):
    from app import worker_secret
    monkeypatch.setitem(worker_secret._state, "path", tmp_path / "s.txt")
    v = worker_secret.ensure_new()
    assert (tmp_path / "s.txt").read_text(encoding="utf-8") == v and worker_secret.check(v)
    assert not worker_secret.check("") and not worker_secret.check(v + "x")


def test_camera_test_roundtrip(db, client):
    assert client.get("/api/presence/config").json()["camera"]["test_pending"] is False
    client.post("/api/presence/camera_test")
    assert client.get("/api/presence/config").json()["camera"]["test_pending"] is True
    res = {"ok": True, "brightness": 2.0, "faces": 0, "width": 640, "height": 480, "backend": "DSHOW"}
    assert client.post("/api/presence/camera_result", json=res).status_code == 403   # 合言葉が要る
    client.post("/api/presence/camera_result", json=res, headers=WORKER_HEADERS)
    c = client.get("/api/presence/config").json()["camera"]
    assert c["test_pending"] is False and c["last"]["brightness"] == 2.0 and "真っ暗" in c["note"]
    client.post("/api/presence/camera_result", json={"ok": True, "brightness": 90.0, "faces": 1}, headers=WORKER_HEADERS)
    assert "正常" in client.get("/api/presence/config").json()["camera"]["note"]
    # 確認の結果は、そのあと届くサンプルで消えない
    client.post("/api/presence/ping", json={"samples": [{"ts": clock.timestamp(), "brightness": 3}]},
                headers=WORKER_HEADERS)
    st = presence_api._camera_state(10)
    assert st["last"]["faces"] == 1 and st["ping"]["brightness"] == 3


# ---------- 📷 カメラの映り方を確かめる ----------
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100 + b"\xff\xd9"


def _frame_body(faces=None, brightness=120.0, error=""):
    return {"jpeg_b64": base64.b64encode(JPEG).decode(), "width": 480, "height": 360,
            "faces": faces if faces is not None else [{"x": 0.38, "y": 0.2, "w": 0.24, "h": 0.32, "score": 0.93}],
            "brightness": brightness, "detector": "yunet", "error": error}


def test_preview_flow_local_only_and_no_store(db, client, monkeypatch):
    t = [1_800_000_000.0]
    monkeypatch.setattr(clock, "timestamp", lambda: t[0])
    monkeypatch.setattr(presence_api, "monitor_state",
                        lambda db, now=None, with_calibration=True: {"reason": "work", "label": "", "monitor": True})
    assert client.get("/api/presence/preview/wanted", headers=WORKER_HEADERS).json() == {"active": False}
    # 確認中でなければ画像は受け取らない
    assert client.post("/api/presence/preview/frame", json=_frame_body(), headers=WORKER_HEADERS).status_code == 409
    r = client.post("/api/presence/preview/start")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and r.json()["active"] is True
    assert client.get("/api/presence/preview/wanted", headers=WORKER_HEADERS).json() == {"active": True}
    assert client.get("/api/presence/preview/wanted").status_code == 403                     # 合言葉が要る
    assert client.post("/api/presence/preview/frame", json=_frame_body()).status_code == 403
    assert client.post("/api/presence/preview/frame", json=_frame_body(), headers=WORKER_HEADERS).status_code == 200
    st = client.get("/api/presence/preview/state")
    assert st.headers["cache-control"] == "no-store"
    j = st.json()
    assert j["status"]["code"] == "ok" and j["status"]["label"] == "在席と判定できています"
    assert j["faces"][0]["score"] == 0.93 and j["guide"] == presence_api.PREVIEW_GUIDE and j["seq"] == 1
    img = client.get("/api/presence/preview/frame.jpg")
    assert img.status_code == 200 and img.content == JPEG and img.headers["content-type"] == "image/jpeg"
    assert img.headers["cache-control"] == "no-store"
    # 遠く（Tailscale）からは見られない
    far = {"X-Forwarded-For": "100.64.0.9"}
    assert client.get("/api/presence/preview/frame.jpg", headers=far).status_code == 403
    assert client.get("/api/presence/preview/state", headers=far).status_code == 403
    assert client.post("/api/presence/preview/start", headers=far).status_code == 403
    # 他のサイトのページからの読み込みは断る
    assert client.get("/api/presence/preview/frame.jpg", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    # 2分で自動で止まり、画像も返さない
    t[0] += presence_api.PREVIEW_SEC + 1
    assert client.get("/api/presence/preview/frame.jpg").status_code == 404
    assert client.get("/api/presence/preview/state").json()["active"] is False
    assert client.post("/api/presence/preview/frame", json=_frame_body(), headers=WORKER_HEADERS).status_code == 409
    assert presence_api._preview["frame"] is None
    # 止めると画像はメモリから消える
    client.post("/api/presence/preview/start")
    client.post("/api/presence/preview/frame", json=_frame_body(), headers=WORKER_HEADERS)
    client.post("/api/presence/preview/stop")
    assert presence_api._preview["frame"] is None and client.get("/api/presence/preview/frame.jpg").status_code == 404


def test_preview_rejects_non_jpeg(db, client, monkeypatch):
    monkeypatch.setattr(presence_api, "monitor_state",
                        lambda db, now=None, with_calibration=True: {"reason": "work", "label": "", "monitor": True})
    client.post("/api/presence/preview/start")
    bad = dict(_frame_body(), jpeg_b64=base64.b64encode(b"GIF89a....").decode())
    assert client.post("/api/presence/preview/frame", json=bad, headers=WORKER_HEADERS).status_code == 422


def test_preview_refused_during_interview_window(db, client, monkeypatch):
    monkeypatch.setattr(presence_api, "monitor_state",
                        lambda db, now=None, with_calibration=True:
                        {"reason": "camera_off", "label": "カメラ停止（面接の前後60分：A社）", "monitor": False})
    r = client.post("/api/presence/preview/start")
    assert r.status_code == 409 and "面接" in r.json()["detail"]
    assert client.post("/api/presence/calibration/start").status_code == 409


def test_preview_status_lines():
    th = {"score": 0.6, "dark": 10}
    ok = {"faces": [{"x": 0.38, "y": 0.2, "w": 0.24, "h": 0.32, "score": 0.9}], "brightness": 100}
    assert presence_api.preview_status(ok, 100, 90, 101, th)["label"] == "在席と判定できています"
    assert presence_api.preview_status({**ok, "brightness": 3}, 100, 90, 101, th)["label"] == "暗すぎます（カバーを確認）"
    assert presence_api.preview_status({**ok, "faces": []}, 100, 90, 101, th)["label"] == "顔が見つかりません"
    weak = {**ok, "faces": [{"x": 0.3, "y": 0.0, "w": 0.2, "h": 0.2, "score": 0.4}]}
    assert presence_api.preview_status(weak, 100, 90, 101, th)["code"] == "no_face"
    assert presence_api.preview_status(None, 0, 90, 120, th)["label"] == "カメラが使えません"
    assert presence_api.preview_status(None, 0, 100, 101, th)["code"] == "starting"
    assert presence_api.preview_status({**ok, "error": "開けません"}, 100, 90, 101, th)["code"] == "unavailable"


def test_framing_hint_for_cut_off_face():
    assert "上が切れて" in presence_api.framing_hint({"x": 0.4, "y": 0.0, "w": 0.2, "h": 0.25})
    assert "下が切れて" in presence_api.framing_hint({"x": 0.4, "y": 0.8, "w": 0.2, "h": 0.2})
    assert "小さく" in presence_api.framing_hint({"x": 0.45, "y": 0.3, "w": 0.05, "h": 0.07})
    assert "点線" in presence_api.framing_hint({"x": 0.0, "y": 0.3, "w": 0.15, "h": 0.2})
    assert presence_api.framing_hint({"x": 0.38, "y": 0.2, "w": 0.24, "h": 0.32}) == ""


# ---------- 較正 ----------
def test_suggest_thresholds_from_synthetic_calibration():
    s = []
    for phase, scores, bright in (("sit", [0.92] * 80 + [0.0] * 10, 110), ("notes", [0.7] * 40 + [0.5] * 20, 105),
                                  ("edges", [0.8] * 50 + [0.0] * 10, 108), ("leave", [0.0] * 55 + [0.35] * 5, 100),
                                  ("cover", [0.0] * 30, 2)):
        s += [{"phase": phase, "score": x, "brightness": bright} for x in scores]
    sug = presence.suggest_thresholds(s)
    assert sug["score"] == 0.5          # 手元を見ている 0.5 まで拾い、離れたときの誤検出（0.35）は拾わない最も高い基準
    assert sug["rates"]["leave"] == 0.0 and sug["rates"]["sit"] > 0.85
    assert 2 < sug["dark"] < 105 and sug["notes"] == []
    # カバーが無い（暗くならない）・座っていても顔が見つからない
    s2 = [{"phase": "sit", "score": 0.0, "brightness": 100}] * 30 + [{"phase": "cover", "score": 0.0, "brightness": 99}] * 10
    sug2 = presence.suggest_thresholds(s2)
    assert sug2["dark"] == policy.PRESENCE_DARK_BRIGHTNESS and len(sug2["notes"]) == 2


def test_calibration_flow(db, client, monkeypatch):
    t = [_at(10).timestamp()]
    monkeypatch.setattr(clock, "timestamp", lambda: t[0])
    monkeypatch.setattr(clock, "now", lambda: datetime.fromtimestamp(t[0]))
    monkeypatch.setattr(presence_api, "class_blocks", lambda db, day: [])
    r = client.post("/api/presence/calibration/start").json()
    assert r["active"] is True and r["phase"]["name"] == "sit"
    # 較正中は在席判定がオフでも監視する（ワーカーがサンプルを送る）
    assert client.get("/api/presence/config").json()["monitor"] is True
    assert client.post("/api/presence/calibration/finish").status_code == 409   # まだ終わっていない
    plan = [("sit", 0.9, 110), ("notes", 0.7, 100), ("edges", 0.75, 100), ("leave", 0.0, 100), ("cover", 0.0, 1)]
    start = t[0]
    k = 0
    for name, mins, *_ in presence.CALIBRATION_PHASES:
        score, bright = next((sc, b) for n, sc, b in plan if n == name)
        for _ in range(mins * 6):   # 10秒ごとにまとめて送る
            t[0] = start + k * 10 + 9
            batch = [{"ts": start + k * 10 + i * 2, "score": score, "brightness": bright} for i in range(5)]
            client.post("/api/presence/ping", json={"samples": batch}, headers=WORKER_HEADERS)
            k += 1
    t[0] = start + presence.CALIBRATION_TOTAL_MIN * 60 + 1
    j = client.get("/api/presence/calibration").json()
    assert j["active"] is False and j["current"]["finished"] is True and j["current"]["counts"]["sit"] == 90
    res = client.post("/api/presence/calibration/finish").json()
    assert res["result"]["score"] == 0.7 and res["saved"]["suggestion"]["score"] == 0.7
    saved = crud.get_setting(db, "presence_calibration")
    assert set(saved["samples"][0]) == {"phase", "score", "brightness"}   # 確からしさと明るさだけ（画像なし）


# ---------- 監視する時間帯 ----------
def test_monitor_state_respects_hours_class_and_enabled(db):
    _gate(db)
    db.commit()
    today = clock.today()
    from app import life_days
    wd = life_days.day_info(db, today.isoformat())["effective_weekday"]  # 祝日・振替でも授業が出るように
    db.add(models.ScheduleBlock(weekday=wd, start="13:00", end="14:30", title="OS", category="大学", enabled=True))
    db.commit()
    mk = lambda h, m: datetime(today.year, today.month, today.day, h, m)  # noqa: E731
    assert presence_api.monitor_state(db, mk(6, 30))["reason"] == "outside"
    assert presence_api.monitor_state(db, mk(21, 0))["reason"] == "outside"
    st = presence_api.monitor_state(db, mk(13, 30))
    assert st["reason"] == "class" and st["camera_ok"] is False
    st = presence_api.monitor_state(db, mk(10, 0))
    assert st["monitor"] is True and st["camera_ok"] is True
    crud.set_setting(db, "presence_enabled", False)
    db.commit()
    st = presence_api.monitor_state(db, mk(10, 0))
    assert st["monitor"] is False and st["reason"] == "off" and st["camera_ok"] is True


def test_monitor_outside_hours_during_gated_habit_window(db):
    _no_defaults(db)
    _gate(db)
    _habit(db, title="夜の英語", start="21:30", end="22:30")
    _habit(db, title="朝の筋トレ", start="05:30", end="06:30")
    habit_options.set_habit_option(db, _hitem(db, "朝の筋トレ"), True, 30, 60)
    opts = crud.get_all_settings(db)["habit_options"]
    opts[_hid(db, "朝の筋トレ")]["since"] = _today()
    crud.set_setting(db, "habit_options", opts)
    db.commit()
    assert presence_api.monitor_state(db, _at(22, 0))["monitor"] is True      # 在席で数える習慣の時間帯
    assert presence_api.monitor_state(db, _at(6, 0))["monitor"] is False      # 画角外の習慣の時間帯は開かない


def test_camera_off_for_habit_and_around_interview_event(db, monkeypatch):
    _no_defaults(db)
    _gate(db)
    _habit(db, title="AI面接の練習", start="07:30", end="08:00")
    habit_options.set_habit_option(db, _hitem(db, "AI面接の練習"), False, 0, 30, camera_off=True)
    _habit(db, title="SPI", start="09:00", end="10:00")
    db.add(models.LifeEvent(date="2026-11-04", start="14:00", end="15:00", title="A社 二次面接", category="就活"))
    db.commit()
    monkeypatch.setattr(gate, "current_exemption", lambda db, now: None)
    monkeypatch.setattr(presence_api, "class_blocks", lambda db, day: [])
    wins = presence_api.camera_off_windows(db, "2026-11-04")
    assert [(w["start"], w["end"], w["source"]) for w in wins] == [("07:30", "08:00", "habit"), ("13:00", "16:00", "event")]
    st = presence_api.monitor_state(db, datetime(2026, 11, 4, 7, 45))
    assert st["camera_ok"] is False and st["monitor"] is False and st["reason"] == "camera_off"
    st = presence_api.monitor_state(db, datetime(2026, 11, 4, 13, 10))
    assert st["reason"] == "camera_off" and "面接" in st["label"]
    st = presence_api.monitor_state(db, datetime(2026, 11, 4, 9, 30))
    assert st["camera_ok"] is True and st["monitor"] is True


# ---------- 画面用のまとめ ----------
def test_day_summary_from_db_and_legacy_file(db, at_time):
    _no_defaults(db)
    _gate(db)
    _habit(db)
    db.commit()
    _feed(db, _samples(_at(10), 20) + _samples(_at(10, 20), 20, ratio=0.0), at_time)
    s = presence_api.day_summary(db, _today())
    assert s["legacy"] is False and s["present_min"] == 20 and s["absent_min"] == 20 and s["rate"] == 50
    assert s["blocks"][0] == {"status": "P", "start": "10:00", "end": "10:20", "minutes": 20}
    assert s["habits"][0]["title"] == "SPI" and s["habits"][0]["timer_only"] is False
    w = presence_api.week_summary(db, _today())
    assert len(w) == 7 and w[-1]["rate"] == 50
    # DB に記録の無い日は以前のファイルを表示にだけ使う
    old = "2026-10-01"
    presence_api.PRESENCE_DIR.mkdir(parents=True, exist_ok=True)
    (presence_api.PRESENCE_DIR / f"{old}.json").write_text(json.dumps({"minutes": {"10:00": "P", "10:01": "A"}}),
                                                          encoding="utf-8")
    s2 = presence_api.day_summary(db, old)
    assert s2["legacy"] is True and s2["present_min"] == 1


def test_window_stats_and_minutes_between():
    data = {"minutes": {"10:00": "P", "10:01": "A", "10:02": "N", "23:59": "P"}}
    st = presence_api.window_stats(data, "10:00", "10:10")
    assert st == {"total_min": 10, "monitored_min": 3, "present_min": 1, "absent_min": 2, "rate": 33}
    assert presence_api._minutes_between("23:58", "00:01") == ["23:58", "23:59", "00:00"]


def test_status_now_codes(db, at_time):
    now = at_time(_at(10, 0, 30))
    assert presence.status_now(db)["code"] == "off"
    _gate(db)
    db.commit()
    assert presence.status_now(db)["code"] == "starting"
    presence.note_monitor({"monitor": False, "reason": "class", "label": "授業中：OS"})
    st = presence.status_now(db)
    assert st["code"] == "paused" and st["warn"]
    presence.note_monitor({"monitor": True, "reason": "work", "label": "監視中"})
    presence.record_samples(db, [{"ts": now.timestamp() - 1, "score": 0.9, "brightness": 2}], now.timestamp())
    assert presence.status_now(db)["code"] == "dark"
    presence.record_samples(db, [{"ts": now.timestamp() - 0.5, "score": 0.0, "brightness": 100}], now.timestamp())
    assert presence.status_now(db)["code"] == "no_face"
    presence.record_samples(db, [{"ts": now.timestamp(), "score": 0.9, "brightness": 100}], now.timestamp())
    assert presence.status_now(db)["code"] == "ok" and presence.status_now(db)["warn"] == ""
    at_time(now + timedelta(seconds=presence.WORKER_STALE_SEC + 5))
    st = presence.status_now(db)
    assert st["code"] == "unavailable" and "カメラが使えません" in st["warn"]


def test_current_habit_shows_presence_status_for_gated_habit(db, monkeypatch):
    _no_defaults(db)
    _gate(db)
    _habit(db, title="SPI", start="00:00", end="23:59")
    monkeypatch.setattr(gate, "current_exemption", lambda db, now: None)
    out = todo_api.current_habit(db)
    assert out["timer_only"] is False and out["presence"]["code"] in ("starting", "unavailable")


# ---------- 「記録だけ」の習慣（F23・2026-11-02） ----------
def _set_record_only(db, title, value=True):
    """テスト用：since を使わず即日で record_only を入れる"""
    opts = dict(crud.get_all_settings(db).get("habit_options") or {})
    opts[_hid(db, title)] = {"off_camera": False, "min_minutes": 0, "record_only": value}
    crud.set_setting(db, "habit_options", opts)
    db.commit()


def test_record_only_habit_not_in_tasks_done(db):
    _no_defaults(db)
    _habit(db, title="筋トレ", start="05:30", end="07:00")
    spi = _habit(db, title="SPI", start="", end="")
    td = quota.todo_today(db)
    assert td["tasks_done"] is False and set(td["remaining"]) == {"筋トレ", "SPI"}
    _set_record_only(db, "筋トレ")
    td = quota.todo_today(db)
    h = {x["title"]: x for x in td["habits"]}
    assert h["筋トレ"]["record_only"] is True and h["SPI"]["record_only"] is False
    assert td["remaining"] == ["SPI"]          # 記録だけの習慣は残りに入らない
    db.add(models.TodoCompletion(item_id=spi.id, date=_today(), at="10:00", level="full"))
    db.commit()
    assert quota.todo_today(db)["tasks_done"] is True


def test_record_only_habit_can_be_checked_but_normal_habit_is_423(db):
    _no_defaults(db)
    kin = _habit(db, title="筋トレ", start="05:30", end="07:00")
    spi = _habit(db, title="SPI", start="", end="")
    _set_record_only(db, "筋トレ")
    td = todo_api.check_item(todo_api.CheckBody(item_id=kin.id, done=True), db)
    assert {x["title"]: x["checked"] for x in td["habits"]}["筋トレ"] is True
    with pytest.raises(HTTPException) as e:
        todo_api.check_item(todo_api.CheckBody(item_id=spi.id, done=True), db)
    assert e.value.status_code == 423


def test_record_only_change_applies_tomorrow(db):
    _no_defaults(db)
    _habit(db, title="筋トレ", start="05:30", end="07:00")
    res = habit_options.set_habit_option(db, _hitem(db, "筋トレ"), False, 0, 90, record_only=True)
    db.commit()
    assert res["record_only"] is False and res["pending"]["record_only"] is True
    assert quota.todo_today(db)["tasks_done"] is False
    opts = crud.get_all_settings(db)["habit_options"]
    opts[_hid(db, "筋トレ")]["since"] = _today()
    crud.set_setting(db, "habit_options", opts)
    db.commit()
    assert habit_options.is_record_only(db, _hitem(db, "筋トレ")) is True
    assert quota.todo_today(db)["tasks_done"] is True
    res = habit_options.set_habit_option(db, _hitem(db, "筋トレ"), False, 0, 90, record_only=False)
    assert res["record_only"] is False and res["timer_only"] is False


def test_record_only_habit_has_no_habit_lock(db, monkeypatch):
    _no_defaults(db)
    _habit(db, title="筋トレ", start="00:00", end="23:59")
    _set_record_only(db, "筋トレ")
    monkeypatch.setattr(gate, "current_exemption", lambda db, now: None)
    assert todo_api.current_habit(db)["habit"] is None
    _set_record_only(db, "筋トレ", False)
    assert todo_api.current_habit(db)["habit"]["title"] == "筋トレ"


def test_camera_only_path_no_longer_completes_habits(db, at_time):
    """カメラだけ（タイマーなし）では習慣は完了しない（2026-11-10：タイマー ∩ 席にいた分）"""
    _no_defaults(db)
    _gate(db)
    it = _habit(db, title="SPI", start="10:00", end="10:30")
    db.commit()
    _feed(db, _samples(_at(10), 30), at_time)
    assert not hasattr(presence_api, "complete_habits_by_presence")
    assert db.execute(select(models.TodoCompletion).where(models.TodoCompletion.item_id == it.id)).first() is None
