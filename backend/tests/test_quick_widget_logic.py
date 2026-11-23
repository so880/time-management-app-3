"""小窓（quick_widget.py → widget/）の Qt を使わない部分のテスト：時間の数え方・タスクの一覧・板の行・
計測中の状態ファイル（引き継ぎ・送り直し・仮の記録）・設定の直し方"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
from widget import clock, state, tasks  # noqa: E402


# ---------- 時間 ----------
def test_fmt_clock_short_and_padded():
    assert clock.fmt_clock(0) == "0:00"
    assert clock.fmt_clock(25 * 60 + 36) == "25:36"
    assert clock.fmt_clock(3600 + 25 * 60 + 36) == "1:25:36"
    assert clock.fmt_clock(5 * 60 + 3, pad=True) == "05:03"
    assert clock.fmt_clock(3600 + 61, pad=True) == "01:01:01"


def test_elapsed_seconds_is_floor_from_start():
    assert clock.elapsed_seconds(None) == 0
    assert clock.elapsed_seconds(100.0, now=159.99) == 59
    assert clock.elapsed_seconds(100.0, now=160.0) == 60
    assert clock.elapsed_seconds(100.0, now=90.0) == 0


def test_next_tick_ms_lands_just_after_the_second():
    assert clock.next_tick_ms(100.0, now=100.25) == 760
    assert clock.next_tick_ms(100.0, now=100.0) == 1010


def test_record_minutes_at_least_one_when_measured():
    assert clock.record_minutes(0) == 0
    assert clock.record_minutes(0.4) == 1
    assert clock.record_minutes(59.9) == 1
    assert clock.record_minutes(125) == 2


# ---------- タスクの一覧・板の行 ----------
def test_collect_tasks_dedup_and_order():
    today = {
        "must": [{"title": "ES", "checked": False}, {"title": "済み", "checked": True}, {"title": "ES"}],
        "habits": [{"title": "SPI", "start": "09:00", "end": "10:00", "need_minutes": 45},
                   {"title": "ES", "start": "1", "end": "2"}],
        "periodic": [{"title": "洗濯"}],
    }
    assignments = [
        {"id": 2, "title": "レポート", "focus": False},
        {"id": 3, "title": "重点", "focus": True},
        {"id": 1, "title": "終わった", "done": True},
        {"id": 4, "title": "無効", "enabled": False},
        {"id": 5, "title": "ES"},
    ]
    out = tasks.collect_tasks(today, assignments)
    assert out["mustdo"] == ["ES"]
    assert out["habits"] == ["SPI", "洗濯"]
    assert out["roulette"] == ["重点", "レポート"]
    # 目標の分数は本体の need_minutes だけ（時間帯から計算しない。欄が無い古い本体なら目標なし）
    assert out["habit_minutes"] == {"SPI": 45}
    old = tasks.collect_tasks({"habits": [{"title": "SPI", "start": "09:00", "end": "10:00"}]}, None)
    assert old["habit_minutes"] == {}
    # 習慣は今日の計測の合計で完了：目標は「今日あと何分」。完了済みは目標なし
    rest = tasks.collect_tasks({"habits": [
        {"title": "SPI", "need_minutes": 30, "done_minutes": 12, "level": "min"},
        {"title": "英語", "need_minutes": 30, "done_minutes": 30, "level": "full"},
        {"title": "読書", "need_minutes": 25, "done_minutes": 0, "level": ""}]}, None)
    assert rest["habit_minutes"] == {"SPI": 18, "読書": 25}


def test_collect_tasks_keeps_one_side_when_other_failed():
    out = tasks.collect_tasks(None, [{"id": 1, "title": "A"}])
    assert out == {"mustdo": [], "roulette": ["A"], "habits": [], "habit_minutes": {}}
    out = tasks.collect_tasks({"must": [{"title": "B"}]}, None)
    assert out["mustdo"] == ["B"] and out["roulette"] == []
    # 形の違う返事でも落ちない
    assert tasks.collect_tasks({"must": "x", "habits": [1]}, {"x": 1})["mustdo"] == []


def test_build_pick_rows_choose_and_record():
    t = {"mustdo": ["ES"], "habits": ["SPI"], "roulette": []}
    rows = tasks.build_pick_rows(t, "", "choose")
    assert [r["kind"] for r in rows] == ["item", "head", "item", "head", "item"]
    assert rows[0]["value"] is None
    rows = tasks.build_pick_rows(t, "sp", "record")
    assert rows[0] == {"kind": "free", "value": "sp", "label": "「sp」として記録"}
    assert [r["value"] for r in rows if r["kind"] == "item"] == ["SPI"]
    rows = tasks.build_pick_rows(t, "spi", "choose")   # 名前がそのまま一致するときは自由記入を出さない
    assert rows[0]["kind"] == "head"
    rows = tasks.build_pick_rows({}, "", "record")
    assert rows[-1]["kind"] == "empty"


# ---------- 計測中の状態ファイル ----------
def _use_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "SESSION_FILE", tmp_path / "quick_widget_session.json")


def test_session_file_roundtrip_and_pending(monkeypatch, tmp_path):
    _use_tmp(monkeypatch, tmp_path)
    assert state.load() == {"session": None, "pending": []}
    state.save_running("ES", 125)
    assert state.load()["session"]["task"] == "ES"
    state.add_pending(state.make_record("ES", 2, 900.0))
    state.begin_await(3, 1000.0)
    data = state.load()
    assert data["session"] is None
    assert [x.get("await", False) for x in data["pending"]] == [False, True]
    # 選んでいる途中は仮の記録を送らない
    assert len(state.pending_to_send(awaiting=True)) == 1
    assert len(state.pending_to_send(awaiting=False)) == 2
    state.settle_await(1000.0)   # 記録しない：仮の記録を外すだけ
    assert len(state.load()["pending"]) == 1
    sent = state.pending_to_send(awaiting=False)
    assert state.pending_to_send(awaiting=False, exclude=sent) == []   # 送っている途中のものは除く
    state.add_pending(state.make_record("後から", 1, 950.0))   # 送っている間に足された記録は消さない
    state.remove_sent(sent)
    assert [x["task"] for x in state.load()["pending"]] == ["後から"]


def test_broken_session_file_is_treated_as_empty(monkeypatch, tmp_path):
    _use_tmp(monkeypatch, tmp_path)
    state.SESSION_FILE.write_text("{壊れた", encoding="utf-8")
    assert state.load() == {"session": None, "pending": []}


def test_plan_restore_resume_or_record():
    now = 10_000.0
    assert state.plan_restore({"task": "ES", "elapsed_sec": 300, "last_seen": now - 60}, now) == ("resume", 300, "ES")
    kind, item = state.plan_restore({"task": None, "elapsed_sec": 150, "last_seen": now - 3600}, now)
    assert kind == "record" and item == {"task": "勉強", "minutes": 2, "at": now - 3600}
    assert state.RESUME_LIMIT_SEC == 10 * 60   # 本体の widget_sessions.CHAIN_GAP_SEC と同じ値
    assert state.plan_restore({"elapsed_sec": 0, "last_seen": now - 3600}, now) == ("record", None)
    kind, item = state.plan_restore({"elapsed_sec": 30, "last_seen": now - 3600}, now)
    assert item["minutes"] == 1


def test_migrate_prefs():
    assert state.migrate_prefs(None) == ({"dock": "tr", "mini_style": "edge", "screen": None}, {})
    assert state.migrate_prefs({"quick_widget_dock": "rm", "quick_widget_mini_style": "edge_thin",
                                "quick_widget_screen": "DISPLAY2"}) == (
        {"dock": "rm", "mini_style": "edge_thin", "screen": "DISPLAY2"}, {})
    # なくなったミニ表示は既定に戻して保存し直す
    assert state.migrate_prefs({"quick_widget_dock": "xx", "quick_widget_mini_style": "circle"}) == (
        {"dock": "tr", "mini_style": "edge", "screen": None}, {"quick_widget_mini_style": "edge"})
