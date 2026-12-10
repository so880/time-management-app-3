"""制限の強化（F20）のテスト：設定ロック・AI審査つき解除。インメモリSQLite（conftest.empty_db）。
時刻は決まった日時（NOON＝今日の12:00）を渡す（テストを動かす時刻・PC のタイムゾーンに左右されない）"""
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from app import clock, crud, gate_api, models
from app.services import gate, google_events


@pytest.fixture()
def db(empty_db, today):
    s = empty_db
    gate.ensure_gate_defaults(s)
    # 未完了の必須を1つ置く → 制限中
    s.add(models.TodoItem(kind="must", title="ES提出", date=today, enabled=True, created=""))
    s.commit()
    return s


@pytest.fixture()
def noon():
    return datetime.combine(clock.today(), datetime.min.time()) + timedelta(hours=12)


def test_locked_settings_cannot_be_weakened(db):
    crud.set_setting(db, "block_process_list", ["a.exe", "b.exe"])
    crud.set_setting(db, "site_block_list", ["YouTube"])
    db.commit()
    for chg in ({"block_enabled": False}, {"site_block_enabled": False},
                {"block_process_list": ["a.exe"]}, {"site_block_list": []}):
        with pytest.raises(HTTPException) as e:
            gate_api.check_settings_change(db, chg)
        assert e.value.status_code == 423
    # 強める方向（追加・オン）は通る
    gate_api.check_settings_change(db, {"block_process_list": ["a.exe", "b.exe", "c.exe"], "block_enabled": True})
    gate_api.check_settings_change(db, {"unrelated": 1})


def test_unlock_requires_long_reason(db, noon):
    with pytest.raises(HTTPException) as e:
        gate_api.request_unlock(db, "短い", "game", now=noon)
    assert e.value.status_code == 422


def test_unlock_requires_valid_window(db, noon):
    with pytest.raises(HTTPException) as e:
        gate_api.request_unlock(db, "あ" * 60, "game", "", "", now=noon)
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        gate_api.request_unlock(db, "あ" * 60, "game", "15:00", "14:00", now=noon)   # 終了が開始より前
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        gate_api.request_unlock(db, "あ" * 60, "game", "10:00", "11:00", now=noon)   # 終了がすでに過ぎている
    assert e.value.status_code == 422


def test_unlock_denied_without_ai(db, noon, today):
    # Gemini キー無し → 審査できない → 却下。記録は残る。解放されない
    r = gate_api.request_unlock(db, "あ" * 60, "game", "13:00", "14:00", now=noon)
    assert r["approved"] is False
    s = crud.get_all_settings(db)
    assert gate.unlock_request_dicts(db)[0]["approved"] is False   # 記録は表に残る（新しい順）
    assert (s.get("emergency_unlock_day") or {}).get("date") != today


def test_unlock_approved_by_ai(db, monkeypatch, noon, today):
    monkeypatch.setattr(gate_api, "ai_judge_unlock", lambda db, reason, s="", e="": {"approve": True, "reason": "ok"})
    r = gate_api.request_unlock(db, "あ" * 60, "game", "13:00", "14:00", now=noon)
    assert r["approved"] is True
    eu = crud.get_all_settings(db)["emergency_unlock_day"]
    assert eu["date"] == today and eu["start"] == "13:00" and eu["end"] == "14:00"
    # 時間帯の外は解放されない。時間帯の中なら解放（ゲームだけ。サイトは申請していない）
    assert gate.gate_state(db, noon)["game_unlocked"] is False
    st = gate.gate_state(db, noon + timedelta(hours=1, minutes=30))
    assert st["game_unlocked"] is True and st["site_unlocked"] is False
    assert gate.gate_state(db, noon + timedelta(hours=2))["game_unlocked"] is False   # 14:00 で終わり


def test_exemption_from_google_calendar(db, monkeypatch, noon, today):
    now = noon
    s_, e_ = "11:55", "12:30"
    old = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S")
    fresh = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S")
    events = [
        {"title": "A社 一次面接", "allday": False, "date": today, "start": s_, "end": e_, "created": old, "recurring": False, "ownedByMe": True},
        {"title": "B社 面接（いま作った）", "allday": False, "date": today, "start": s_, "end": e_, "created": fresh, "recurring": False, "ownedByMe": True},
        {"title": "ランチ", "allday": False, "date": today, "start": s_, "end": e_, "created": old, "recurring": False, "ownedByMe": True},
    ]
    monkeypatch.setattr(google_events, "google_events_for", lambda db, d: events)
    ws = gate.exemption_windows(db, today)
    assert [w["title"] for w in ws] == ["A社 一次面接"]   # 24時間前に作られたものだけ
    st = gate.gate_state(db, now)
    assert st["exempt"]["title"] == "A社 一次面接"
    assert st["game_unlocked"] is True and st["site_unlocked"] is True


def test_habit_cannot_be_checked_manually(db):
    from app import todo_api
    h = models.TodoItem(kind="habit", title="英語", weekdays="0,1,2,3,4,5,6", start="08:00", end="08:30",
                        enabled=True, created="2026-01-01 00:00:00")
    db.add(h)
    db.commit()
    with pytest.raises(HTTPException) as e:
        todo_api.check_item(todo_api.CheckBody(item_id=h.id, done=True, level="full"), db)
    assert e.value.status_code == 423


def test_judge_parsing(db, monkeypatch):
    from app import ai_client
    monkeypatch.setattr(ai_client, "call_ai", lambda *a, **k: 'はい {"approve": "true", "reason": "x"}')
    assert gate_api.ai_judge_unlock(db, "r")["approve"] is False   # 文字列の "true" は承認扱いにしない
    monkeypatch.setattr(ai_client, "call_ai", lambda *a, **k: '{"approve": true, "reason": "必要"}')
    assert gate_api.ai_judge_unlock(db, "r")["approve"] is True
    monkeypatch.setattr(ai_client, "call_ai", lambda *a, **k: 'よくわからない')
    assert gate_api.ai_judge_unlock(db, "r")["approve"] is False


def test_concurrent_unlock_requests_do_not_exceed_limit(tmp_path, monkeypatch, noon):
    """AI の審査を待っている間に同時に申請が届いても、上限（回数・却下後の待ち）を超えて審査に回さない。
    審査中の申請は先に「審査中」として記録され、回数に数える"""
    import threading
    import time

    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite:///" + (tmp_path / "t.db").as_posix(), connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session() as s:
        gate.ensure_gate_defaults(s)
        s.commit()
    judged = []

    def slow_judge(db, reason, s="", e=""):
        judged.append(1)
        time.sleep(0.3)
        return {"approve": False, "reason": "no"}

    monkeypatch.setattr(gate_api, "ai_judge_unlock", slow_judge)
    results = []

    def one():
        with Session() as s:
            try:
                results.append(gate_api.request_unlock(s, "あ" * 60, "game", "13:00", "14:00", now=noon)["ok"])
            except HTTPException as e:
                results.append(e.status_code)

    threads = [threading.Thread(target=one) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(judged) == 1 and results.count(True) == 1 and results.count(429) == 4
    with Session() as s:
        rows = s.execute(select(models.UnlockRequest)).scalars().all()
        assert len(rows) == 1 and rows[0].judge == "no" and rows[0].approved is False
    engine.dispose()


def test_pending_unlock_request_counts_toward_daily_max(db, monkeypatch, noon):
    """審査中のまま残った申請（返事が来なかった）も1日の回数に数える"""
    for i in range(2):
        db.add(models.UnlockRequest(ts=noon.strftime("%Y-%m-%d ") + f"0{i}:00:00", reason="r", gates="game",
                                    start="13:00", end="14:00", approved=False, judge=gate_api.UNLOCK_PENDING_JUDGE))
    db.commit()
    with pytest.raises(HTTPException) as e:
        gate_api.check_unlock_limits(db, "13:00", "14:00", noon)
    assert e.value.status_code == 429


def _after_21(**kw):
    """21:00 過ぎ：勉強目標は達成・ノルマも完了、時間帯だけが外（2026-11-08 の表示の不具合の状態）"""
    st = {"tasks_done": True, "goal_met": True, "game_window_open": False, "game_base": False,
          "game_unlocked": False, "study_minutes": 413, "target_value": 180,
          "game_window": {"start": "07:00", "end": "21:00"}}
    st.update(kw)
    return st


def test_weaken_refusal_names_only_unmet_conditions(db, monkeypatch):
    """断る理由は満たしていない条件だけ。目標を達成していれば「勉強目標が未達成」と書かない（判定は変えない＝423 のまま）"""
    crud.set_setting(db, "block_process_list", ["a.exe"])
    db.commit()
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: _after_21())
    for chg in ({"block_enabled": False}, {"gas_url": "https://script.google.com/macros/s/x/exec"}):
        with pytest.raises(HTTPException) as e:
            gate_api.check_settings_change(db, chg)
        assert e.value.status_code == 423
        assert "時間帯（07:00〜21:00）の外" in e.value.detail
        assert "勉強目標が未達成" not in e.value.detail and "ノルマが未完了" not in e.value.detail
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: _after_21(goal_met=False, game_window_open=True))
    with pytest.raises(HTTPException) as e:
        gate_api.check_settings_change(db, {"block_enabled": False})
    assert "勉強目標が未達成" in e.value.detail and "の外" not in e.value.detail


def test_game_status_study_ok_is_goal_only(db, monkeypatch):
    """/api/game/status の study_ok は勉強時間 ≥ 目標だけ（時間帯は is_unlock_time に分ける）"""
    from app import focus_api
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: _after_21())
    gs = focus_api.game_status(db)
    assert gs["study_ok"] is True and gs["is_unlock_time"] is False and gs["unlocked"] is False
