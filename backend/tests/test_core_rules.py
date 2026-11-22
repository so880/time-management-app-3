"""判定を1か所にまとめた部品のテスト：時刻の計算（policy）・ノルマの判定（quota_status）・
「ゲームができるか」の1本の道（gate_state）・GET は書かない・入力の確認（422）・時間割の共通の計算。"""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock, crud, focus_api, life_schedule, logic, main, models, policy, todo_api
from app.services import gate, quota


# ---------- 時刻 ----------
def test_parse_and_format_hm():
    assert policy.parse_hm("9:05") == 545 and policy.parse_hm("23:59") == 1439
    assert policy.parse_hm("24:00") is None and policy.parse_hm("") is None and policy.parse_hm(None) is None
    assert policy.minutes_to_hm(545) == "09:05" and policy.minutes_to_hm(1440 + 5) == "00:05"


def test_span_minutes_rules():
    assert policy.span_minutes("10:00", "11:30") == 90
    assert policy.span_minutes("23:00", "01:00") == 120          # 日またぎ
    assert policy.span_minutes("10:00", "10:00") == 24 * 60      # 同じ時刻は24時間（0分にしない＝制限が強い側）
    assert policy.span_minutes("", "10:00") is None and policy.span_minutes("x", "y") is None


def test_habit_length_and_shortening_use_same_rule():
    """習慣の規定時間と「時間帯を短くする」の判定が同じ数え方（以前は開始＝終了で 1440 と 0 に分かれていた）"""
    it = models.TodoItem(start="22:00", end="00:30")
    assert quota.habit_duration_minutes(it) == 150
    assert quota.habit_duration_minutes(models.TodoItem(start="", end="")) == quota.DEFAULT_HABIT_MINUTES
    assert quota.habit_duration_minutes(models.TodoItem(start="10:00", end="10:00")) == 1440


def test_lead_ok_counts_seconds_and_formats():
    start = datetime(2026, 11, 10, 10, 0)
    assert policy.lead_ok("2026-11-09 10:00:00", start) is True
    assert policy.lead_ok("2026-11-09T10:00:00", start) is True
    assert policy.lead_ok("2026-11-09 10:00:01", start) is False     # 1秒でも足りなければ不可
    assert policy.lead_ok("2026-11-09 09:59", start) is True          # 秒なしは :59 とみなす
    assert policy.lead_ok("2026-11-09 10:00", start) is False
    assert policy.lead_ok("", start) is False and policy.lead_ok("壊れた", start) is False


def test_eu_applies_is_shared_and_strict():
    eu = {"date": "2026-11-10", "gates": "site", "start": "13:00", "end": "15:00"}
    assert policy.eu_applies(eu, "site", "2026-11-10", "13:00") is True
    assert policy.eu_applies(eu, "site", "2026-11-10", "15:00") is False
    assert policy.eu_applies(eu, "game", "2026-11-10", "14:00") is False
    assert policy.eu_applies(dict(eu, end="壊れた"), "site", "2026-11-10", "14:00") is False   # 読めない時刻は効かない
    assert policy._unlocked_at("site", "14:00", goal_met=False, tasks_done=False, eu=eu, exemptions=[],
                               day="2026-11-10") is True


def test_game_window_cannot_be_overridden():
    """ゲームの時間帯は引数でも変えられない（07:00〜21:00 固定）"""
    with pytest.raises(TypeError):
        logic.is_unlock_time(datetime(2026, 11, 10, 22, 0), {"start": "00:00", "end": "23:59"})
    assert logic.is_unlock_time(datetime(2026, 11, 10, 22, 0)) is False


# ---------- ノルマの判定（quota_status） ----------
@pytest.fixture()
def habit_db(empty_db, today):
    s = empty_db
    created = clock.shift_day(today, -5) + " 00:00:00"
    s.add(models.TodoItem(kind="habit", title="英語", weekdays="0,1,2,3,4,5,6", start="10:00", end="10:30",
                          enabled=True, created=created))
    s.add(models.TodoItem(kind="must", title="ES", date=today, enabled=True, created=""))
    s.commit()
    return s


def _ids(db):
    return {it.title: it.id for it in db.execute(select(models.TodoItem)).scalars().all()}


def test_quota_status_needs_must_and_habits(habit_db, today):
    ids = _ids(habit_db)
    q = quota.quota_status(habit_db, today)
    assert q["done"] is False and set(q["remaining"]) == {"ES", "英語"}
    quota.mark_done(habit_db, ids["ES"], today, "full")
    quota.mark_done(habit_db, ids["英語"], today, "full")
    assert quota.quota_status(habit_db, today)["done"] is True


def test_quota_status_min_never_unlocks(habit_db, today):
    """着手（min）は解放条件を満たさない（2026-11-08 依頼者の決定で強めた。前の日に完了していても同じ）"""
    ids = _ids(habit_db)
    quota.mark_done(habit_db, ids["ES"], today, "full")
    quota.mark_done(habit_db, ids["英語"], today, "min")
    q = quota.quota_status(habit_db, today)
    assert q["habits"][0]["done"] is False and q["done"] is False
    assert "forced" not in q["habits"][0]          # 「2日続けて未完了」の決まりは消した
    quota.mark_done(habit_db, ids["英語"], clock.shift_day(today, -1), "full")
    q = quota.quota_status(habit_db, today)
    assert q["habits"][0]["done"] is False and q["done"] is False
    quota.mark_done(habit_db, ids["英語"], today, "full")     # 格上げで完了
    assert quota.quota_status(habit_db, today)["done"] is True


def test_quota_status_record_only_is_not_required(habit_db, today):
    ids = _ids(habit_db)
    quota.mark_done(habit_db, ids["ES"], today, "full")
    crud.set_setting(habit_db, "habit_options", {str(ids["英語"]): {"record_only": True}})
    assert quota.quota_status(habit_db, today)["done"] is True


def test_quota_range_matches_single_days_and_stats(habit_db, today):
    """何日分をまとめて数えても、1日ずつ数えても同じ。最近の傾向（stats）も同じ判定を使う"""
    ids = _ids(habit_db)
    y = clock.shift_day(today, -1)
    quota.mark_done(habit_db, ids["英語"], y, "full")
    habit_db.commit()
    rng = quota.quota_status_range(habit_db, clock.shift_day(today, -3), today)
    for d, q in rng.items():
        assert q == quota.quota_status(habit_db, d)
    assert rng[y]["done"] is True and rng[today]["done"] is False
    from app import life_stats
    stats = {r["date"]: r for r in life_stats.stats_recent(4, habit_db)}
    assert stats[y]["gate_done"] is True and stats[today]["gate_done"] is False


def test_todo_today_habit_rows_have_need_minutes(habit_db):
    h = quota.todo_today(habit_db)["habits"][0]
    assert h["need_minutes"] == 30
    assert h["done_minutes"] == 0


def test_todo_today_habit_done_minutes_sums_today_study_logs(habit_db, today):
    """done_minutes は今日の「勉強」の記録の合計（表示用）。スマホから始めた計測（📱）・昨日・気分転換・別の名前は数えない
    （📱 は 2026-11-09 依頼者の決定 B で数えないことにした）。
    完了の判定は変えない（12分の着手は着手のまま）"""
    ids = _ids(habit_db)
    y = clock.shift_day(today, -1)
    crud.add_log(habit_db, today + " 09:00:00", "勉強", "英語", minutes=7)
    crud.add_log(habit_db, today + " 11:00:00", "勉強(短縮修了)", "📱 英語", minutes=5)
    crud.add_log(habit_db, today + " 12:00:00", "気分転換", "英語", minutes=20)
    crud.add_log(habit_db, y + " 23:00:00", "勉強", "英語", minutes=40)
    crud.add_log(habit_db, today + " 13:00:00", "勉強", "数学", minutes=50)
    quota.mark_done(habit_db, ids["英語"], today, "min")
    habit_db.commit()
    h = quota.todo_today(habit_db)["habits"][0]
    assert h["done_minutes"] == 7
    assert h["level"] == "min" and h["need_minutes"] == 30
    assert quota.quota_status(habit_db, today)["habits"][0] == {k: v for k, v in h.items()
                                                                if k not in ("done_minutes", "measured_minutes", "timer_only")}


# ---------- 「ゲームができるか」は gate_state だけ ----------
def test_game_status_and_roll_follow_gate_state(habit_db, monkeypatch):
    """ゲームの状態の画面・ルーレットは、承認された解除・特例を含めた gate_state の結果と同じになる"""
    noon = datetime.combine(clock.today(), datetime.min.time()) + timedelta(hours=12)
    monkeypatch.setattr(clock, "now", lambda: noon)
    crud.set_setting(habit_db, "emergency_unlock_day", {"date": clock.today_str(), "gates": "game",
                                                        "start": "11:00", "end": "13:00"})
    habit_db.commit()
    st = gate.gate_state(habit_db)
    assert st["game_unlocked"] is True and st["tasks_done"] is False   # 承認された解除の時間帯
    gs = focus_api.game_status(habit_db)
    assert gs["unlocked"] is True and gs["is_unlock_time"] is True and "window_changeable" not in gs
    assert focus_api.can_game(habit_db) is True
    assert focus_api.roulette_roll(habit_db)["can_game"] is True


def test_gate_state_does_not_write(habit_db):
    before = crud.get_all_settings(habit_db)
    gate.gate_state(habit_db)
    habit_db.commit()
    assert crud.get_all_settings(habit_db) == before


def test_publish_gate_writes_fresh_snapshot(habit_db, today):
    gate.publish_gate(habit_db)
    habit_db.commit()
    gt = crud.get_setting(habit_db, "gate_today")
    assert gt["date"] == today and gt["tasks_done"] is False and policy.gate_fresh(gt)


# ---------- GET は書かない ----------
def test_get_routes_do_not_write(empty_db, monkeypatch):
    """GET /api/state・/api/assignments・/api/briefing・/api/game/status・/api/todo/today は DB に書かない"""
    from app import database, life_assignments, life_briefing
    db = empty_db
    db.add(models.RecurringAssignment(title="毎週レポート", weekday=0, enabled=True))
    db.commit()
    writes = []
    from sqlalchemy import event

    @event.listens_for(db, "before_flush")
    def _spy(session, ctx, instances):
        if session.new or session.dirty or session.deleted:
            writes.append((list(session.new), list(session.dirty), list(session.deleted)))
    focus_api.read_state(db)
    life_assignments.list_assignments(db)
    life_briefing.briefing(db)
    focus_api.game_status(db)
    todo_api.get_today(db)
    assert writes == [] and not db.new and not db.dirty and not db.deleted
    assert database  # noqa: B018（import の確認）


# ---------- 入力の確認（422） ----------
@pytest.fixture()
def client(empty_db, monkeypatch):
    from app.database import get_db
    main.app.dependency_overrides[get_db] = lambda: empty_db
    yield TestClient(main.app, base_url="http://localhost")
    main.app.dependency_overrides.clear()


@pytest.mark.parametrize("url", ["/api/life/day?date=2026-13-01", "/api/life/day?date=abc",
                                 "/api/life/summary?date=2026-02-30", "/api/life/calendar?month=2026-13",
                                 "/api/life/events?date=x"])
def test_invalid_dates_are_422_not_500(client, url):
    r = client.get(url)
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], str) and "入力の形式" in r.json()["detail"]


def test_invalid_bodies_are_422(client):
    assert client.post("/api/todo/check", json={"item_id": 1, "level": "half"}).status_code == 422
    assert client.post("/api/todo/items", json={"kind": "weird", "title": "x"}).status_code == 422
    assert client.post("/api/habits", json={"title": "x", "start": "10:00", "end": "11:00",
                                            "weekdays": [8]}).status_code == 422
    assert client.post("/api/life/schedule", json={"weekday": 1, "start": "9:00", "end": "25:00",
                                                   "title": "x"}).status_code == 422
    assert client.patch("/api/state", json={"study_time_total": 999}).status_code == 422
    assert client.post("/api/roulette/choose", json={"category": "遊び", "task": "x"}).status_code == 422


def test_missing_and_conflict_codes(client):
    assert client.put("/api/todo/items/999", json={"kind": "must", "title": "x"}).status_code == 404
    assert client.post("/api/task/finish").status_code == 409   # 実行中のタスクが無い


def test_background_upload_checks_content(client):
    r = client.post("/api/background/upload", files={"file": ("a.png", b"not an image", "image/png")})
    assert r.status_code == 422
    from app import settings_api
    big = b"\x89PNG\r\n\x1a\n" + b"0" * settings_api.BG_MAX_BYTES
    assert client.post("/api/background/upload", files={"file": ("a.png", big, "image/png")}).status_code == 413


# ---------- 時間割の共通の計算 ----------
def test_blocks_for_uses_override_and_cancellation(empty_db):
    db = empty_db
    day = "2026-11-10"   # 火曜
    b_mon = models.ScheduleBlock(weekday=0, start="09:00", end="10:30", title="月1", category="大学", enabled=True)
    b_tue = models.ScheduleBlock(weekday=1, start="13:00", end="14:30", title="火3", category="大学", enabled=True)
    db.add_all([b_mon, b_tue, models.ScheduleBlock(weekday=1, start="07:00", end="07:30", title="古い習慣",
                                                   category="習慣", enabled=True)])
    db.commit()
    assert [b["title"] for b in life_schedule.blocks_for(db, day)] == ["火3"]      # 習慣の古いブロックは出さない
    db.add(models.DayOverride(date=day, mode="weekday", weekday=0))              # 月曜の時間割で振替
    db.add(models.ScheduleCancellation(date=day, block_id=b_mon.id))
    db.commit()
    blocks = life_schedule.blocks_for(db, day, "大学")
    assert [(b["title"], b["cancelled"]) for b in blocks] == [("月1", True)]
    rng = life_schedule.blocks_between(db, "2026-11-09", "2026-11-11", "大学")
    assert [b["title"] for b in rng["2026-11-09"]] == ["月1"] and rng["2026-11-09"][0]["cancelled"] is False


def test_replace_must_rows_batches_and_keeps_completion(habit_db, today):
    ids = _ids(habit_db)
    quota.mark_done(habit_db, ids["ES"], today, "full", at="09:15")
    quota.mark_done(habit_db, ids["英語"], today, "full")
    habit_db.commit()
    quota.replace_must_titles(habit_db, ["ES", "面接準備"])   # 完了済みの ES は消してもよい・残せば記録を引き継ぐ
    habit_db.commit()
    es = habit_db.execute(select(models.TodoItem).where(models.TodoItem.title == "ES")).scalars().one()
    c = quota.completion(habit_db, es.id, today)
    assert c is not None and c.at == "09:15"


def test_habit_rates_count_only_full(habit_db, today):
    """達成率は完了（full）だけを数える。着手（min）は数えない（2026-11-08 依頼者の決定）"""
    from app import life_habits
    ids = _ids(habit_db)
    quota.mark_done(habit_db, ids["英語"], today, "min")
    quota.mark_done(habit_db, ids["英語"], clock.shift_day(today, -1), "full")
    habit_db.commit()
    r = life_habits._habit_rates(habit_db, quota.habit_items(habit_db), 2, clock.today())
    assert r[ids["英語"]]["done"] == 1 and r[ids["英語"]]["expected"] == 2
    daily = {d["date"]: d for d in life_habits.habits_daily_rates(2, habit_db)}
    assert daily[today]["done"] == 0 and daily[clock.shift_day(today, -1)]["done"] == 1
