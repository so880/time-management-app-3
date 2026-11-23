"""⏱ 自動のタイマー（2026-11-19 依頼者の決定）のテスト。インメモリ SQLite。カメラ・PC の様子は作りもの（本物のカメラは開かない）。

確かめること（依頼者の指定）
- 始める条件（席にいる・画面に向かっている・スマホでない・ゲームと動画サイトが無い）と、YouTube では自動で始まらないこと
- 止める条件（席を離れた・スマホを2分・ゲーム・動画サイト）と、区間は集中が切れ始めた時刻まで
- 保留は答えるまで何にも数えない（解放の判定にも入らない）
- 「勉強」「習慣」「いいえ」「答えずに日付が変わる」のそれぞれ
- 手のタイマーはゲームで止まる（YouTube では止まらない）
- 同じ時間を二重に数えない（手のタイマーの区間・前の自動の計測のあとからだけ始める・自動の計測は手の記録にならない）
- スマホ（Tailscale）からは答えられない
- 本体を再起動しても保留が消えない・増えない
"""
import sys
from datetime import datetime, timedelta
from unittest.mock import ANY

import pytest
from fastapi.testclient import TestClient

from app import (clock, config, crud, main, models, policy, remote_access, sessions, widget_api, widget_sessions,
                 worker_secret)
from app.database import get_db
from app.services import activity, autotimer, gate, presence, quota

DAY = datetime(2026, 11, 19)


def at(h, m=0, s=0, day=DAY):
    return day.replace(hour=h, minute=m, second=s)


@pytest.fixture(autouse=True)
def _fresh():
    autotimer.reset_memory()
    yield
    autotimer.reset_memory()


@pytest.fixture()
def now(monkeypatch):
    """clock.now / clock.timestamp をその日時に固定する"""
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


def minutes(db, start: datetime, n: int, state: str = "P", live: bool = True):
    """start から n 分の在席の1分の判定を書く"""
    for i in range(n):
        d, hm = presence._minute_key(start.timestamp() + 60 * i)
        row = db.get(models.PresenceMinute, (d, hm))
        if row is None:
            row = models.PresenceMinute(date=d, minute=hm, state=state, samples=30, detected=30, dark=0,
                                        liveness_ok=live)
            db.add(row)
        row.state = state
        row.liveness_ok = live
    db.flush()


def pc(t0: datetime, t1: datetime, game=False, video=False, step=10):
    """t0〜t1 の PC の様子（step 秒ごと）"""
    t = t0.timestamp()
    while t <= t1.timestamp():
        autotimer.note_pc(game, video, "game.exe" if game else "", now_ts=t)
        t += step


def camera_ok(ts: float):
    presence._monitor.update({"at": ts, "state": {"monitor": True, "camera_ok": True, "reason": "work"}})


def view(**kw):
    base = dict(alive=True, supports_auto=True, last_ping=0.0)
    base.update(kw)
    return autotimer.TimerView(**base)


def start_auto(db, now, t: datetime = None):
    """10:00〜 席にいる・PC に問題なし → 10:03:30 に自動で始め、小窓が確かめる。始めた番号と開始の時刻を返す"""
    t = t or at(10, 3, 30)
    minutes(db, at(10, 0), 3)
    pc(at(9, 59, 55), t)
    ts = now(t)
    camera_ok(ts)
    acts = autotimer.tick(db, view(), ts)
    assert acts == [{"do": "start", "id": f"auto-{int(at(10, 1).timestamp())}", "started_at": at(10, 1).timestamp()}]
    sid = acts[0]["id"]
    autotimer.tick(db, view(running=True, auto_id=sid, started_at=at(10, 1).timestamp()), ts)
    assert autotimer.status()["session"]["state"] == "running"
    return sid


def run_until(db, now, sid, t: datetime, **kw):
    """自動の計測を続けたまま t まで進めて1回判断する"""
    pc(at(10, 3, 40), t, **kw)
    ts = now(t)
    camera_ok(ts)
    return autotimer.tick(db, view(running=True, auto_id=sid, started_at=at(10, 1).timestamp()), ts)


# ---------- 始める ----------
def test_starts_after_two_present_minutes_backdated(gated, now):
    sid = start_auto(gated, now)
    assert sid.startswith("auto-")
    # 始めた時刻は条件を満たし始めた分（10:01）の始めにさかのぼる（start_auto の中で確かめた）


def test_waits_until_two_minutes(gated, now):
    minutes(gated, at(10, 0), 1)
    pc(at(9, 59, 55), at(10, 2, 30))
    ts = now(at(10, 2, 30))
    camera_ok(ts)
    assert autotimer.tick(gated, view(), ts) == []
    assert "2分続くと" in autotimer.status()["text"]


@pytest.mark.parametrize("kw,text", [({"video": True}, "動画サイト"), ({"game": True}, "ゲーム")])
def test_no_start_with_youtube_or_game(gated, now, kw, text):
    minutes(gated, at(10, 0), 3)
    pc(at(9, 59, 55), at(10, 3, 30), **kw)
    ts = now(at(10, 3, 30))
    camera_ok(ts)
    assert autotimer.tick(gated, view(), ts) == []
    assert text in autotimer.status()["text"]


def test_no_start_without_pc_info_camera_or_new_widget(gated, now):
    minutes(gated, at(10, 0), 3)
    ts = now(at(10, 3, 30))
    camera_ok(ts)
    assert autotimer.tick(gated, view(), ts) == []                      # PC の様子が分からない
    assert "PC の様子" in autotimer.status()["text"]
    pc(at(9, 59, 55), at(10, 3, 30))
    assert autotimer.tick(gated, view(supports_auto=False), ts) == []   # 古い小窓には始める指示を出さない
    assert autotimer.tick(gated, view(running=True), ts) == []          # 手のタイマーが動いている
    presence._monitor.update({"at": ts, "state": {"monitor": False, "camera_ok": False, "reason": "class"}})
    assert autotimer.tick(gated, view(), ts) == []                      # 授業中（カメラを使わない時間）
    assert "カメラを使わない" in autotimer.status()["text"]


def test_no_start_when_absent_or_photo(gated, now):
    minutes(gated, at(10, 0), 3)
    minutes(gated, at(10, 2), 1, state="A")
    pc(at(9, 59, 55), at(10, 3, 30))
    ts = now(at(10, 3, 30))
    camera_ok(ts)
    assert autotimer.tick(gated, view(), ts) == []
    minutes(gated, at(10, 2), 1, state="P", live=False)   # 写真の疑い
    assert autotimer.tick(gated, view(), ts) == []


def test_disabled_never_starts(gated, now):
    crud.set_setting(gated, autotimer.KEY_ENABLED, False)
    minutes(gated, at(10, 0), 3)
    pc(at(9, 59, 55), at(10, 3, 30))
    ts = now(at(10, 3, 30))
    camera_ok(ts)
    assert autotimer.tick(gated, view(), ts) == []
    assert autotimer.status()["state"] == "off"


BASE = {"face_w": 0.2, "shoulder_w": 0.4, "head_pitch": 0.1, "head_drop": 0.8, "face_cy": 0.4}


def _activity_ready(db):
    crud.set_setting(db, activity.KEY_THRESHOLDS, {"value": {**policy.ACTIVITY_THRESHOLDS_DEFAULT, "baseline": BASE},
                                                   "since": "", "prev": None})
    db.commit()


def _phone_samples(start: datetime, n_min: int):
    """見張りの候補（スマホ）を2秒ごとに入れる（activity.record_samples の結果と同じ形）"""
    with activity._lock:
        for i in range(n_min * 30):
            activity._watch_buf.append((start.timestamp() + 2 * i, "phone"))


def test_phone_blocks_start_only_when_thresholds_applied(gated, now):
    minutes(gated, at(10, 0), 3)
    pc(at(9, 59, 55), at(10, 3, 30))
    _phone_samples(at(10, 1), 2)
    ts = now(at(10, 3, 30))
    camera_ok(ts)
    # しきい値（本人の基準）が無い間はスマホの判定を使わない：在席・ゲーム・動画サイトだけで始める
    assert autotimer.tick(gated, view(), ts)[0]["do"] == "start"
    autotimer.reset_memory()
    _activity_ready(gated)
    pc(at(9, 59, 55), at(10, 3, 30))
    _phone_samples(at(10, 1), 2)
    crud.set_setting(gated, autotimer.KEY_SESSION, None)   # 前の判断で始めた計測を消してから、もう一度判断する
    assert autotimer.tick(gated, view(), ts) == []
    assert "スマホ" in autotimer.status()["text"]


def test_watch_requested_only_when_present_and_idle(gated, now):
    ts = now(at(10, 0, 30))
    presence._last.update({"ts": ts - 2, "state": "face"})
    autotimer.tick(gated, view(), ts)
    assert activity.watching(ts)
    _activity_ready(gated)
    assert activity.wanted(crud.get_all_settings(gated), ts)["active"] is True   # しきい値があれば数値を頼む
    presence._last.update({"ts": ts - 2, "state": "no_face"})
    autotimer.tick(gated, view(), ts)
    assert not activity.watching(ts)


# ---------- 止める ----------
def test_stop_when_away_three_minutes(gated, now):
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 18)            # 10:03〜10:20 席にいる
    minutes(gated, at(10, 21), 3, state="A")
    acts = run_until(gated, now, sid, at(10, 24, 30))
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]
    p = autotimer.pending_list(gated)["pending"]
    assert len(p) == 1 and p[0]["end"] == at(10, 21).timestamp() and p[0]["minutes"] == 20
    assert p[0]["reason"] == "away" and p[0]["credited_estimate"] == 20


def test_short_absence_does_not_stop(gated, now):
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 10)
    minutes(gated, at(10, 13), 2, state="A")
    minutes(gated, at(10, 15), 3)
    assert run_until(gated, now, sid, at(10, 18, 30)) == []


def test_stop_when_phone_two_minutes(gated, now):
    _activity_ready(gated)
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 30)
    _phone_samples(at(10, 12), 1)
    assert run_until(gated, now, sid, at(10, 13, 30)) == []   # 1分だけでは止めない
    _phone_samples(at(10, 13), 1)
    acts = run_until(gated, now, sid, at(10, 14, 30))
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]
    p = autotimer.pending_list(gated)["pending"][0]
    assert p["end"] == at(10, 12).timestamp() and p["reason"] == "phone"   # スマホを見ていた分は入れない


@pytest.mark.parametrize("kw,reason", [({"game": True}, "game"), ({"video": True}, "video")])
def test_stop_when_game_or_video_opened(gated, now, kw, reason):
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 30)
    pc(at(10, 3, 40), at(10, 15))
    pc(at(10, 15, 10), at(10, 15, 10), **kw)
    ts = now(at(10, 15, 12))
    camera_ok(ts)
    acts = autotimer.tick(gated, view(running=True, auto_id=sid), ts)
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]
    p = autotimer.pending_list(gated)["pending"][0]
    assert p["reason"] == reason and p["end"] <= at(10, 15, 10).timestamp()   # 開いた後の分は入れない


def test_stop_when_pc_info_stops(gated, now):
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 30)
    pc(at(10, 3, 40), at(10, 10))
    ts = now(at(10, 12))
    camera_ok(ts)
    assert autotimer.tick(gated, view(running=True, auto_id=sid), ts) == [{"do": "stop_auto", "id": sid, "note": ANY}]
    assert autotimer.pending_list(gated)["pending"][0]["reason"] == "pc_unknown"


def test_manual_stop_by_user_makes_pending_and_cooldown(gated, now):
    start_auto(gated, now)
    minutes(gated, at(10, 3), 30)
    pc(at(10, 3, 40), at(10, 20))
    ts = now(at(10, 20))
    camera_ok(ts)
    assert autotimer.tick(gated, view(running=False, stopped_at=at(10, 19).timestamp()), ts) == []
    p = autotimer.pending_list(gated)["pending"][0]
    assert p["reason"] == "manual" and p["end"] == at(10, 19).timestamp()
    # 手で止めたあとは、席にいても AUTOTIMER_COOLDOWN_MIN 分は自動で始めない
    minutes(gated, at(10, 20), 5)
    pc(at(10, 20), at(10, 24))
    ts = now(at(10, 24))
    camera_ok(ts)
    assert autotimer.tick(gated, view(stopped_at=at(10, 19).timestamp()), ts) == []
    assert "手で止めた" in autotimer.status()["text"]


def test_short_auto_session_is_dropped(gated, now):
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 1)
    minutes(gated, at(10, 4), 3, state="A")
    acts = run_until(gated, now, sid, at(10, 7, 30))
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]
    assert autotimer.pending_list(gated)["pending"] == []   # 3分（AUTOTIMER_MIN_PENDING_MIN 未満）は聞かずに捨てる
    # 小窓には「答えてください」ではなく、数えない理由を出す（答える先が無いのに聞かない）
    assert "答えてください" not in acts[0]["note"] and "5分未満" in acts[0]["note"]


# ---------- 40分を超える自動の計測（2026-11-22：40分を超えると 0分で捨てられていた） ----------
def test_long_auto_session_over_40_minutes_makes_pending(gated, now):
    """PC の様子が途切れず届いていれば、40分を超えても保留が正しく作られる"""
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 49)                 # 10:03〜10:51 席にいる
    minutes(gated, at(10, 52), 3, state="A")
    acts = run_until(gated, now, sid, at(10, 55, 30))
    p = autotimer.pending_list(gated)["pending"]
    assert len(p) == 1 and p[0]["reason"] == "away" and p[0]["minutes"] == 51
    assert p[0]["end"] == at(10, 52).timestamp()
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]
    assert "答えてください" in acts[0]["note"]


def test_long_auto_session_still_checks_from_start(gated, now):
    """確かめる範囲は計測の始めから全部（動画サイトを開いた時刻までで切る。厳しさは変えない）"""
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 60)
    pc(at(10, 3, 40), at(10, 9, 50))
    pc(at(10, 10), at(10, 10), video=True)
    pc(at(10, 10, 10), at(11, 0))
    ts = now(at(11, 0, 5))
    camera_ok(ts)
    acts = autotimer.tick(gated, view(running=True, auto_id=sid, started_at=at(10, 1).timestamp()), ts)
    p = autotimer.pending_list(gated)["pending"][0]
    assert p["reason"] == "video" and p["end"] == at(10, 9, 50).timestamp()
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]


def test_pc_history_covers_longest_session_and_memory_is_small():
    """PC の様子は自動の計測の最長（記録の上限）まで残す。10秒ごとに9時間送っても数千件・1MB 未満"""
    assert policy.AUTOTIMER_PC_KEEP_SEC >= (sessions.MAX_LOG_MINUTES * 60 + policy.AUTOTIMER_PC_STALE_SEC
                                            + policy.AUTOTIMER_TICK_SEC)
    t0 = at(8, 0).timestamp()
    for i in range(9 * 3600 // policy.AUTOTIMER_PC_REPORT_SEC):
        autotimer.note_pc(False, False, "", now_ts=t0 + i * policy.AUTOTIMER_PC_REPORT_SEC)
    n = len(autotimer._pc)
    assert n <= policy.AUTOTIMER_PC_KEEP_SEC // policy.AUTOTIMER_PC_REPORT_SEC + 1
    size = sys.getsizeof(autotimer._pc) + sum(sys.getsizeof(r) + sum(sys.getsizeof(x) for x in r)
                                              for r in autotimer._pc)
    assert size < 1_000_000


def test_max_length_session_ends_at_limit_not_zero(gated, now):
    """8時間（記録の上限）で止めるときも、PC の様子が残っているので 0分にならない"""
    sid = start_auto(gated, now)
    end = at(10, 1) + timedelta(minutes=sessions.MAX_LOG_MINUTES)
    minutes(gated, at(10, 3), sessions.MAX_LOG_MINUTES + 5)
    pc(at(10, 3, 40), end + timedelta(seconds=30))
    ts = now(end + timedelta(seconds=30))
    camera_ok(ts)
    acts = autotimer.tick(gated, view(running=True, auto_id=sid, started_at=at(10, 1).timestamp()), ts)
    p = autotimer.pending_list(gated)["pending"][0]
    assert p["reason"] == "max" and p["minutes"] == sessions.MAX_LOG_MINUTES
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]


def test_logs_start_stop_and_pending_at_warning(gated, now, caplog):
    """止めた理由・始めた時刻・保留を作ったか捨てたか（理由つき）を warning で1行ずつ残す"""
    caplog.set_level("WARNING", logger=autotimer.__name__)
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 1)
    minutes(gated, at(10, 4), 3, state="A")
    run_until(gated, now, sid, at(10, 7, 30))
    text = "\n".join(r.getMessage() for r in caplog.records if r.levelname == "WARNING")
    assert "始める指示を出しました（10:01 から" in text
    assert "小窓が計測を始めました" in text
    assert "止めました：席を離れた（10:01〜10:04・3分）→ 保留にせず捨てました" in text
    assert "2026-11-19 10:07:30" in text   # 行に時刻を入れる（backend.log の行には時刻が付かない）


# ---------- 手のタイマー ----------
def test_manual_timer_stops_on_game_not_on_youtube(gated, now):
    ts = now(at(10, 5))
    pc(at(10, 4), at(10, 5), video=True)
    assert autotimer.tick(gated, view(running=True, started_at=at(10, 0).timestamp()), ts) == []
    pc(at(10, 5, 10), at(10, 5, 10), game=True)
    ts = now(at(10, 5, 12))
    acts = autotimer.tick(gated, view(running=True, started_at=at(10, 0).timestamp()), ts)
    stop = next(a for a in acts if a["do"] == "stop_manual")
    assert stop["reason"] == "game" and stop["cut_at"] == at(10, 5).timestamp()   # ゲームを開く前までを記録する
    # 同じ計測には1回だけ
    assert autotimer.tick(gated, view(running=True, started_at=at(10, 0).timestamp()), ts) == []
    # アプリの集中モードも
    acts = autotimer.tick(gated, view(focus_started_at=at(10, 1).timestamp()), ts)
    assert {"do": "stop_focus", "reason": "game"} in acts


def test_widget_api_game_stop_records_without_asking(db, now, monkeypatch):
    monkeypatch.setattr(widget_api, "SessionLocal", lambda: _NoClose(db))
    ts = now(at(10, 5))
    widget_api.widget.update(widget_api.schemas.WidgetPing(running=True, task="SPI", started_at=ts - 300,
                                                          sent_at=ts, features=["auto"]), ts)
    autotimer.note_pc(False, False, now_ts=ts - 10)
    autotimer.note_pc(True, False, "game.exe", now_ts=ts)
    widget_api.autotimer_tick(ts)
    # 止めた理由と区切りを付ける（小窓は尋ねずに、区切りまでの分を記録する）
    assert widget_api.widget.take_command(ts) == {"stop": True, "record_reason": "ゲームを開いた", "cut_at": ts - 10}


# ---------- 保留は数えない・答え ----------
@pytest.fixture()
def pending(gated, now):
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 18)
    minutes(gated, at(10, 21), 3, state="A")
    run_until(gated, now, sid, at(10, 24, 30))
    gated.commit()
    return autotimer.pending_list(gated)["pending"][0]


def test_pending_is_not_counted(pending, gated):
    assert crud.study_minutes(gated) == 0
    assert gate.gate_state(gated)["study_minutes"] == 0
    assert gated.query(models.ActivityLog).count() == 0


def test_answer_study_counts_only_credited(pending, gated, now):
    minutes(gated, at(10, 10), 1, state="X")   # 勉強ではない（本番の判定）の分は数えない
    now(at(10, 30))
    out = autotimer.answer(gated, pending["id"], "study")
    gated.commit()
    assert out["credited_minutes"] == 19
    assert crud.study_minutes(gated) == 19
    log = gated.query(models.ActivityLog).one()
    assert log.minutes == 19 and log.credited_minutes == 19 and log.content == autotimer.STUDY_CONTENT
    with pytest.raises(autotimer.AnswerError) as e:
        autotimer.answer(gated, pending["id"], "study")   # 2回目は数えない
    assert e.value.status == 409
    assert crud.study_minutes(gated) == 19


def test_answer_habit_completes_like_manual_timer(pending, gated, now):
    quota.upsert_habit(gated, "SPI", set(range(7)), "10:00", "10:20")
    gated.commit()
    now(at(10, 30))
    assert "SPI" in autotimer.pending_list(gated)["habits"]
    out = autotimer.answer(gated, pending["id"], "habit", "SPI")
    gated.commit()
    assert out["credited_minutes"] == 20 and out["habit_level"] == "full"
    item = gated.query(models.TodoItem).filter_by(title="SPI").one()
    assert quota.completion(gated, item.id, "2026-11-19").level == "full"


def test_answer_habit_must_be_today(pending, gated, now):
    now(at(10, 30))
    with pytest.raises(autotimer.AnswerError) as e:
        autotimer.answer(gated, pending["id"], "habit", "存在しない習慣")
    assert e.value.status == 422


def test_answer_no_counts_nothing(pending, gated, now):
    now(at(10, 30))
    out = autotimer.answer(gated, pending["id"], "no")
    gated.commit()
    assert out["credited_minutes"] == 0
    assert crud.study_minutes(gated) == 0 and gated.query(models.ActivityLog).count() == 0
    assert autotimer.pending_list(gated)["recent"][0]["status"] == "no"


def test_unanswered_expires_next_day(pending, gated, now):
    nxt = DAY + timedelta(days=1)
    ts = now(at(8, 0, day=nxt))
    autotimer.tick(gated, view(), ts)
    gated.commit()
    assert autotimer.pending_list(gated)["pending"] == []
    with pytest.raises(autotimer.AnswerError) as e:
        autotimer.answer(gated, pending["id"], "study")
    assert e.value.status == 410
    assert crud.study_minutes(gated, "2026-11-19") == 0 and crud.study_minutes(gated, "2026-11-20") == 0


def test_answer_counts_only_from_midnight(gated, now):
    """日付をまたいだ自動の計測：答えた日の 0 時以降だけを数える（前の日の分はその日のうちに答えていない）"""
    minutes(gated, at(23, 50), 10)
    nxt = DAY + timedelta(days=1)
    minutes(gated, at(0, 0, day=nxt), 20)
    autotimer._mem.update({"loaded": True, "pending": [{
        "id": "auto-x", "start": at(23, 50).timestamp(), "end": at(0, 20, day=nxt).timestamp(), "day": "2026-11-20",
        "minutes": 30, "reason": "away", "reason_label": "席を離れた", "status": "pending", "created_at": 0}]})
    now(at(0, 30, day=nxt))
    out = autotimer.answer(gated, "auto-x", "study")
    gated.commit()
    assert out["credited_minutes"] == 20
    assert crud.study_minutes(gated, "2026-11-20") == 20 and crud.study_minutes(gated, "2026-11-19") == 0


# ---------- 二重に数えない ----------
def test_auto_starts_only_after_manual_session_ends(gated, now):
    for i in range(0, 361, 20):   # 手のタイマー 10:00〜10:06（本体が確かめた区間）
        widget_sessions.observe(gated, "SPI", now=at(10, 0).timestamp() + i)
    gated.commit()
    minutes(gated, at(10, 0), 10)
    pc(at(9, 59, 55), at(10, 9, 30))
    ts = now(at(10, 7, 30))
    camera_ok(ts)
    assert autotimer.tick(gated, view(), ts) == []        # 10:05〜10:06 は手のタイマーの中
    ts = now(at(10, 9, 30))
    camera_ok(ts)
    acts = autotimer.tick(gated, view(), ts)
    assert acts and acts[0]["started_at"] >= at(10, 6).timestamp()


def test_next_auto_session_starts_after_previous_end(pending, gated, now):
    minutes(gated, at(10, 24), 5)
    pc(at(10, 24, 30), at(10, 28, 30))
    ts = now(at(10, 28, 30))
    camera_ok(ts)
    acts = autotimer.tick(gated, view(stopped_at=at(10, 24, 31).timestamp()), ts)
    assert acts and acts[0]["started_at"] >= pending["end"]


class _NoClose:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def client(db, monkeypatch):
    main.app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(widget_api, "SessionLocal", lambda: _NoClose(db))
    yield TestClient(main.app, base_url="http://127.0.0.1")
    main.app.dependency_overrides.clear()


def test_auto_session_is_not_a_manual_record(gated, client, now):
    """自動の計測の ping は手のタイマーの区間にならない：小窓（古い版など）が記録を送っても 0 分"""
    t0 = at(10, 0).timestamp()
    for i in range(0, 1201, 20):
        now(at(10, 0) + timedelta(seconds=i))
        client.post("/api/widget/ping", json={"running": True, "task": "", "started_at": t0, "sent_at": t0 + i,
                                              "auto": "auto-1", "features": ["auto"]})
    assert widget_sessions.observed_seconds(gated, t0 + 1200) == 0
    r = client.post("/api/logs", json={"content": "勉強", "category": "勉強", "minutes": 20, "end_at": t0 + 1200})
    assert r.json()["recorded_minutes"] == 0
    assert crud.study_minutes(gated) == 0


def test_widget_command_carries_auto_start_and_stop(client, now):
    ts = now(at(10, 0))
    widget_api.widget.update(widget_api.schemas.WidgetPing(running=False, sent_at=ts, features=["auto"]), ts)
    widget_api.widget.set_command(start=autotimer.TASK_LABEL, auto={"id": "auto-1", "started_at": ts - 120})
    cmd = client.get("/api/widget/command", params={"ack": 0}).json()
    assert cmd["start"] == autotimer.TASK_LABEL and cmd["auto"] == {"id": "auto-1", "started_at": ts - 120}
    widget_api.widget.update(widget_api.schemas.WidgetPing(running=True, auto="auto-1", started_at=ts - 120,
                                                          sent_at=ts + 1, features=["auto"]), ts + 1)
    st = client.get("/api/widget/status").json()
    assert st["auto"] is True and st["task"] == autotimer.TASK_LABEL
    widget_api.widget.set_command(stop=True, auto_stop="auto-1")
    cmd = client.get("/api/widget/command", params={"ack": cmd["id"]}).json()
    assert cmd["stop"] is True and cmd["auto_stop"] == "auto-1"


def test_app_start_replaces_auto_session(client, now):
    ts = now(at(10, 0))
    widget_api.widget.update(widget_api.schemas.WidgetPing(running=True, auto="auto-1", started_at=ts - 300,
                                                          sent_at=ts, features=["auto"]), ts)
    r = client.post("/api/widget/start", json={"task": "SPI"})
    assert r.status_code == 200
    cmd = client.get("/api/widget/command", params={"ack": 0}).json()
    assert cmd["start"] == "SPI" and cmd["replace_auto"] is True


def test_settings_api_cannot_write_autotimer_keys(client, gated):
    for key in autotimer.SETTING_KEYS:
        r = client.put("/api/settings", json={key: []})
        assert r.status_code in (403, 422, 423), key
    assert crud.get_setting(gated, autotimer.KEY_PENDING) is None


def test_answer_api_and_config(client, pending, gated, now):
    now(at(10, 30))
    r = client.post("/api/autotimer/answer", json={"id": pending["id"], "choice": "study"})
    assert r.status_code == 200 and r.json()["credited_minutes"] == 20
    assert client.post("/api/autotimer/answer", json={"id": pending["id"], "choice": "no"}).status_code == 409
    assert client.put("/api/autotimer/config", json={"enabled": False}).json() == {"ok": True, "enabled": False}
    assert client.get("/api/autotimer/status").json()["enabled"] is False


def test_pc_report_requires_worker_secret(client):
    WORKER_HEADERS = {worker_secret.HEADER: "test-worker-secret"}   # conftest が入れる合言葉
    assert client.post("/api/autotimer/pc", json={"game": False, "video": True}).status_code == 403
    assert client.post("/api/autotimer/pc", json={"game": False, "video": True},
                       headers=WORKER_HEADERS).status_code == 200
    assert autotimer.pc_info()["video"] is True


# ---------- スマホからは答えられない ----------
HOST = "desktop-abc.tail1234.ts.net"
LOGIN = "owner@example.com"


def test_remote_cannot_answer(db, pending, monkeypatch):
    monkeypatch.setattr(remote_access, "_read_config", lambda: {"enabled": True, "host": HOST, "login": LOGIN})
    monkeypatch.setattr(config.appctl(), "tailscale_exe", lambda: None)
    remote_access.forget_config()
    assert "/api/autotimer/answer" not in remote_access.REMOTE_WRITE_PATHS
    main.app.dependency_overrides[get_db] = lambda: db
    try:
        c = TestClient(main.app, base_url=f"https://{HOST}")
        r = c.post("/api/autotimer/answer", json={"id": pending["id"], "choice": "study"},
                   headers={"Tailscale-User-Login": LOGIN, "X-Forwarded-For": "100.64.0.2", "Origin": f"https://{HOST}"})
        assert r.status_code == 403
    finally:
        main.app.dependency_overrides.clear()
        remote_access.forget_config()
    assert crud.study_minutes(db) == 0


# ---------- 本体の再起動 ----------
def test_restart_keeps_pending_and_session_without_duplicates(gated, now):
    sid = start_auto(gated, now)
    minutes(gated, at(10, 3), 30)
    run_until(gated, now, sid, at(10, 10))
    gated.commit()
    autotimer.reset_memory()   # 本体の再起動（メモリが消える）
    pc(at(10, 9, 50), at(10, 10, 30))
    ts = now(at(10, 10, 30))
    camera_ok(ts)
    # 小窓が同じ番号で続けている：そのまま続く（起動直後に小窓が届くまでの間も止めない）
    assert autotimer.tick(gated, view(running=True, auto_id=sid), ts) == []
    assert autotimer.status()["session"]["id"] == sid
    minutes(gated, at(10, 40), 3, state="A")
    pc(at(10, 10, 40), at(10, 43, 30))
    ts = now(at(10, 43, 30))
    camera_ok(ts)
    autotimer.tick(gated, view(running=True, auto_id=sid), ts)
    gated.commit()
    autotimer.reset_memory()
    assert len(autotimer.pending_list(gated)["pending"]) == 1
    ts = now(at(10, 44))
    camera_ok(ts)
    acts = autotimer.tick(gated, view(running=True, auto_id=sid), ts)   # 小窓がまだ続けていれば止めるだけ
    assert acts == [{"do": "stop_auto", "id": sid, "note": ANY}]
    gated.commit()
    autotimer.reset_memory()
    assert len(autotimer.pending_list(gated)["pending"]) == 1


def test_widget_closed_ends_session_at_close_time(gated, now):
    start_auto(gated, now)
    minutes(gated, at(10, 3), 30)
    pc(at(10, 3, 40), at(10, 20))
    ts = now(at(10, 20))
    camera_ok(ts)
    autotimer._mem["loaded_at"] = 0
    acts = autotimer.tick(gated, view(alive=False, last_ping=at(10, 15).timestamp()), ts)
    assert acts == []
    p = autotimer.pending_list(gated)["pending"][0]
    assert p["reason"] == "widget" and p["end"] == at(10, 15).timestamp()


def test_policy_game_open_ignores_background_launchers():
    assert policy.autotimer_game_open(["steam.exe", "steamwebhelper.exe"]) is False
    assert policy.autotimer_game_open(["steam.exe"], foreground="Steam.exe") is True
    assert policy.autotimer_game_open(["eldenring.exe", "steam.exe"]) is True
    assert policy.autotimer_game_open([]) is False
