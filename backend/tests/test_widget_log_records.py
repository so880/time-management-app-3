"""小窓・集中モードの記録（POST /api/logs・sessions.record_session）のテスト。インメモリSQLite。

- 本体が ping で確かめた計測時間までしか記録しない（curl で分数だけ送る抜け道を防ぐ）
- 1件の分数の上限・送り直しは「終わった時刻」の日付で記録・未来の時刻は 422
- 「使用済み」の区間と記録は同じ commit（記録が失敗したら区間も使用済みにならない）
- 記録の時点で習慣を自動完了（勉強だけ・今日の分だけ）。集中モードの終了でも同じ
"""
import time
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import clock, crud, focus_api, models, schemas, sessions, widget_sessions
from app.services import gate, quota


@pytest.fixture()
def db(empty_db, today):
    s = empty_db
    gate.ensure_gate_defaults(s)
    s.add(models.TodoItem(kind="habit", title="英語", weekdays="0,1,2,3,4,5,6", start="10:00", end="10:30",
                          enabled=True, created=""))
    s.commit()
    return s


def _log_rows(db):
    return db.execute(select(models.ActivityLog)).scalars().all()


def _ping_for(db, minutes: int, end_ts: float, task: str = "数学"):
    """小窓が end_ts まで minutes 分、20秒ごとに ping を送っていたことにする"""
    t = end_ts - minutes * 60
    while t <= end_ts:
        widget_sessions.observe(db, task, now=t)
        t += 20
    db.commit()


def test_log_without_observed_widget_is_not_recorded(db):
    """curl などで分数だけ送っても記録されない（本体が ping を見ていない）"""
    r = focus_api.create_log(schemas.LogBody(content="数学", minutes=600), db)
    assert r["recorded_minutes"] == 0 and _log_rows(db) == []


def test_log_is_limited_to_observed_minutes(db):
    now = time.time()
    _ping_for(db, 30, now)
    r = focus_api.create_log(schemas.LogBody(content="数学", minutes=300), db)
    assert 30 <= r["recorded_minutes"] <= 32
    # 同じ区間はもう使えない（同じ時間を二度記録させない）
    assert focus_api.create_log(schemas.LogBody(content="数学", minutes=30), db)["recorded_minutes"] == 0


def test_log_honest_record_is_kept(db):
    now = time.time()
    _ping_for(db, 45, now)
    assert focus_api.create_log(schemas.LogBody(content="数学", minutes=45), db)["recorded_minutes"] == 45


def test_widget_restart_gap_is_chained(db):
    """小窓の再起動（数分の途切れ）をはさんでも、前後の区間を合計する"""
    now = time.time()
    _ping_for(db, 20, now - 25 * 60)     # 再起動前の20分
    _ping_for(db, 20, now)               # 5分止まって、再起動後の20分
    assert focus_api.create_log(schemas.LogBody(content="数学", minutes=40), db)["recorded_minutes"] == 40


def test_log_minutes_are_capped(db):
    now = time.time()
    _ping_for(db, 600, now)
    focus_api.create_log(schemas.LogBody(content="数学", minutes=100000), db)
    assert sum(r.minutes for r in _log_rows(db)) == sessions.MAX_LOG_MINUTES


def test_log_resend_uses_end_time_date(db):
    yesterday_noon = datetime.combine(clock.today() - timedelta(days=1), datetime.min.time()) + timedelta(hours=12)
    _ping_for(db, 30, yesterday_noon.timestamp())
    focus_api.create_log(schemas.LogBody(content="数学", minutes=30, end_at=yesterday_noon.timestamp()), db)
    rows = _log_rows(db)
    assert len(rows) == 1 and str(rows[0].date).startswith((clock.today() - timedelta(days=1)).isoformat())


def test_log_rejects_future_end_time(db):
    with pytest.raises(HTTPException) as e:
        focus_api.create_log(schemas.LogBody(content="数学", minutes=30, end_at=time.time() + 3600), db)
    assert e.value.status_code == 422


def test_claim_is_in_same_transaction_as_log(db, monkeypatch):
    """記録の追加が失敗したら、区間の「使用済み」も取り消される（同じ時間をあとで記録できる）"""
    now = time.time()
    _ping_for(db, 30, now)

    def broken(*a, **k):
        raise RuntimeError("記録に失敗")
    real = sessions.record_session
    monkeypatch.setattr(sessions, "record_session", broken)
    with pytest.raises(RuntimeError):
        focus_api.create_log(schemas.LogBody(content="数学", minutes=30), db)
    db.rollback()
    monkeypatch.setattr(sessions, "record_session", real)
    assert focus_api.create_log(schemas.LogBody(content="数学", minutes=30), db)["recorded_minutes"] >= 30


# ---------- 記録の共通処理（sessions.record_session） ----------
def test_record_session_completes_habit_at_record_time(db, today):
    now = clock.now()
    rec = sessions.record_session(db, category="勉強", content="英語", minutes=30, end_ts=now.timestamp(), now=now)
    db.commit()
    assert rec.habit_level == "full" and rec.today_minutes == 30
    assert quota.completion(db, db.execute(select(models.TodoItem)).scalars().first().id, today) is not None


def test_record_session_min_level_and_non_study(db):
    now = clock.now()
    assert sessions.record_session(db, category="勉強", content="英語", minutes=6,
                                   end_ts=now.timestamp(), now=now).habit_level == "min"
    # 「中断」「気分転換」は習慣の完了に数えない
    assert sessions.record_session(db, category="中断", content="英語", minutes=60,
                                   end_ts=now.timestamp(), now=now).habit_level == ""
    assert sessions.record_session(db, category="気分転換", content="英語", minutes=60,
                                   end_ts=now.timestamp(), now=now).habit_level == ""


def test_record_session_splits_midnight_and_counts_only_today(db, frozen_now):
    """0時をまたいだ計測は日ごとに分け、習慣には今日の分だけ数える"""
    now = frozen_now(datetime.combine(clock.today(), datetime.min.time()) + timedelta(minutes=10))
    rec = sessions.record_session(db, category="勉強", content="英語", minutes=40, end_ts=now.timestamp(),
                                  details={"done_text": "単語"}, now=now)
    assert [r.minutes for r in rec.logs] == [30, 10]
    assert rec.logs[0].done_text == "" and rec.logs[-1].done_text == "単語"
    assert "日付をまたいだ" in rec.logs[0].note
    assert rec.today_minutes == 10 and rec.habit_level == "min"


def test_habit_completes_on_cumulative_minutes_today(db, today):
    """2026-11-08 依頼者の決定：今日の PC のタイマーの記録の合計で完了（12分＋18分＝30分で full）"""
    now = clock.now()
    assert sessions.record_session(db, category="勉強", content="英語", minutes=12,
                                   end_ts=now.timestamp(), now=now).habit_level == "min"
    assert sessions.record_session(db, category="勉強", content="英語", minutes=18,
                                   end_ts=now.timestamp(), now=now).habit_level == "full"
    db.commit()
    h = quota.todo_today(db)["habits"][0]
    assert h["level"] == "full" and h["done"] is True and h["done_minutes"] == 30


def test_habit_29_minutes_is_not_full_and_min_does_not_unlock(db, today):
    """合計 29 分（規定 30 分）は着手のまま。着手（min）は解放条件を満たさない（制限を強めた）"""
    now = clock.now()
    for m in (10, 10, 9):
        sessions.record_session(db, category="勉強", content="英語", minutes=m, end_ts=now.timestamp(), now=now)
    db.commit()
    q = quota.quota_status(db, today)
    assert q["habits"][0]["level"] == "min" and q["habits"][0]["done"] is False
    assert q["done"] is False and "英語" in q["remaining"]
    assert gate.gate_state(db, now)["site_unlocked"] is False


def test_habit_cumulative_ignores_yesterday_phone_and_other_categories(db, today, frozen_now):
    """0時より前の分・iPhone のタイマーの記録・勉強以外のカテゴリは今日の合計に入れない"""
    now = frozen_now(datetime.combine(clock.today(), datetime.min.time()) + timedelta(minutes=5))
    rec = sessions.record_session(db, category="勉強", content="英語", minutes=30, end_ts=now.timestamp(), now=now)
    assert rec.today_minutes == 5 and rec.habit_level == "min"          # 25分は前日分
    sessions.record_session(db, category="勉強", content="📱 英語", minutes=60, end_ts=now.timestamp(),
                            bgm="スマホ", now=now, habit=False)        # iPhone の記録（phone_inbox と同じ形）
    sessions.record_session(db, category="気分転換", content="英語", minutes=60, end_ts=now.timestamp(), now=now)
    db.commit()
    assert quota.habit_minutes_on(db, today)["英語"] == 5
    # 小窓の計測中の分（まだ記録になっていない分）は pending として足せる：5＋25＝30 → full
    assert quota.auto_complete_habit_by_study(db, "英語", 24, now) == "min"
    assert quota.auto_complete_habit_by_study(db, "英語", 25, now) == "full"


def test_task_finish_records_and_completes_habit_without_review(db, today):
    """集中モードの「終了」の時点で習慣が完了する（ふりかえりを閉じても消えない）"""
    crud.update_state(db, {"current_task": {"カテゴリ": "勉強", "タスク": "英語", "duration": 30},
                           "start_time": time.time() - 31 * 60, "page": "active"})
    db.commit()
    st = focus_api.task_finish(db)
    assert st["page"] == "review" and st["pending_review"]["habit_done"] is True
    habit = db.execute(select(models.TodoItem)).scalars().first()
    assert quota.completion(db, habit.id, today).level == "full"
    assert crud.study_minutes(db, today) >= 30


def test_task_shorten_uses_gate_for_can_game(db, monkeypatch):
    """早期修了の再抽選も、ゲームを入れるかは解放判定（gate_state）の結果だけで決める"""
    seen = []
    real = gate.gate_state

    def spy(db_, now=None):
        out = real(db_, now)
        seen.append(out["game_unlocked"])
        return out
    monkeypatch.setattr(gate, "gate_state", spy)
    crud.update_state(db, {"current_task": {"カテゴリ": "勉強", "タスク": "数学", "duration": 30},
                           "start_time": time.time() - 60, "page": "active"})
    db.commit()
    focus_api.task_shorten(db)
    assert seen and seen[-1] is False   # ノルマ未完了なのでゲームは出さない


def test_ping_and_post_loop_cannot_accumulate_minutes(db):
    """ping を1回送って記録を送る、を繰り返しても分数は増えない（余裕の秒数を分数に足さない）"""
    total = 0
    for _ in range(50):
        widget_sessions.observe(db, "数学")
        db.commit()
        total += focus_api.create_log(schemas.LogBody(content="数学", minutes=480), db)["recorded_minutes"]
    assert total == 0 and _log_rows(db) == []


def test_short_segments_count_as_zero(db):
    """ping の間隔より短い区間（ping 2回が10秒差）は 0 秒。59秒の区間は 0 分（切り捨て）"""
    now = time.time()
    widget_sessions.observe(db, "数学", now=now - 10)
    widget_sessions.observe(db, "数学", now=now)
    assert widget_sessions.observed_seconds(db, now) == 0
    assert widget_sessions.claim_minutes(db, now) == 0
    widget_sessions.reset_cache()
    t0 = now + 1000
    for t in (t0, t0 + 20, t0 + 40, t0 + 59):
        widget_sessions.observe(db, "数学", now=t)
    assert widget_sessions.observed_seconds(db, t0 + 59) == 59
    assert widget_sessions.claim_minutes(db, t0 + 59) == 0


def _other(db):
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=db.get_bind(), autoflush=False)()


def test_memory_is_updated_only_after_commit(db):
    """区間の記録・「使用済み」はメモリにも commit の後で入る（取り消したら何も残らない）"""
    now = time.time()
    widget_sessions.observe(db, "数学", now=now - 600)
    widget_sessions.observe(db, "数学", now=now)
    other = _other(db)
    assert widget_sessions.observed_seconds(other, now) == 0     # まだ commit していない
    db.rollback()
    assert widget_sessions.observed_seconds(other, now) == 0     # 取り消した区間は残らない
    _ping_for(db, 30, now)                                      # commit まで行う
    assert widget_sessions.observed_seconds(other, now) == 30 * 60
    other.close()


def test_claim_rolled_back_can_be_claimed_again(db):
    now = time.time()
    _ping_for(db, 30, now)
    assert widget_sessions.claim_minutes(db, now) == 30
    db.rollback()                                               # 記録に失敗した
    assert widget_sessions.claim_minutes(db, now) == 30         # 区間は使われていない
    db.commit()
    assert widget_sessions.claim_minutes(db, now) == 0


def test_concurrent_claims_do_not_use_same_segment(db):
    """記録の API が同時に2本来ても、commit 前の区間は押さえてあるので二重に数えない"""
    now = time.time()
    _ping_for(db, 30, now)
    other = _other(db)
    assert widget_sessions.claim_minutes(db, now) == 30
    assert widget_sessions.claim_minutes(other, now) == 0
    db.commit()
    other.rollback()
    assert widget_sessions.claim_minutes(other, now) == 0       # commit 後は使用済み
    other.close()


# ---------- 開始・終了の知らせ（POST /api/widget/state）を本体の時計で区間に入れる ----------
@pytest.fixture()
def state_api(db, monkeypatch, frozen_now):
    """widget_state が使う DB をテストの DB に。時刻は frozen_now で進める"""
    from sqlalchemy.orm import sessionmaker

    from app import widget_api
    monkeypatch.setattr(widget_api, "SessionLocal", sessionmaker(bind=db.get_bind(), autoflush=False))
    base = datetime.combine(clock.today(), datetime.min.time()) + timedelta(hours=12)

    def at(sec):
        frozen_now(base + timedelta(seconds=sec))
        return (base + timedelta(seconds=sec)).timestamp()

    def push(sec, running, task="SPI"):
        t = at(sec)
        widget_api.widget_state(schemas.WidgetPing(running=running, task=task if running else "",
                                                   started_at=t if running else None, sent_at=t))
        return t
    return at, push


def test_exact_25_minutes_records_25_and_completes_habit(db, state_api):
    """ちょうど25分で止めた計測は25分（最後の ping は24分40秒でも、終了の知らせの時刻まで数える）"""
    at, push = state_api
    db.add(models.TodoItem(kind="habit", title="SPI", weekdays="0,1,2,3,4,5,6", start="09:00", end="09:25",
                           enabled=True, created=""))
    db.commit()
    t0 = push(0, True)
    from app import widget_api
    for k in range(1, 75):                     # 20秒ごとの ping（最後は 24分40秒）
        at(20 * k)
        widget_api.widget_ping(schemas.WidgetPing(running=True, task="SPI", elapsed_sec=20 * k, started_at=t0,
                                                  sent_at=t0 + 20 * k))
    db.expire_all()
    t_end = push(1500, False)                   # 25:00 ちょうどに終了
    r = focus_api.create_log(schemas.LogBody(category="勉強", content="SPI", minutes=25, end_at=t_end), db)
    assert r["recorded_minutes"] == 25 and r["habit_level"] == "full"


def test_state_push_loop_cannot_accumulate_minutes(db, state_api):
    """開始・終了の知らせと記録を繰り返しても、本体の時計で経った時間がなければ 0 分"""
    at, push = state_api
    total = 0
    for i in range(30):
        push(i * 3, True)
        t = push(i * 3 + 1, False)
        widget_sessions.observe(db, "SPI", now=t)   # ping も混ぜる
        db.commit()
        total += focus_api.create_log(schemas.LogBody(content="SPI", minutes=480, end_at=t), db)["recorded_minutes"]
    assert total == 0


def test_fake_running_push_without_pings_gives_zero(db, state_api):
    """「計測中」と1回知らせて10分後に「止めた」と知らせても、その間に ping が無ければ確かめた時間は 0"""
    at, push = state_api
    push(0, True)
    t = push(600, False)
    assert focus_api.create_log(schemas.LogBody(content="SPI", minutes=10, end_at=t), db)["recorded_minutes"] == 0


def test_immediate_stop_push_gives_zero(db, state_api):
    at, push = state_api
    push(0, True)
    t = push(5, False)
    assert focus_api.create_log(schemas.LogBody(content="SPI", minutes=1, end_at=t), db)["recorded_minutes"] == 0
