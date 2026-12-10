"""ルーレットの順番（2026-12-07 依頼者の決定 3・4。2026-11-08 の2段階を置き換え）のテスト：
① 今日の必須の未完了 → ② シートの1段目（今日やる分）→ ③ シートの2段目＋ルーレット項目で期限7日以内 →
④ シートの3段目で締め切りのあるもの＋ルーレット項目で期限8日以上先 → ⑤ 締め切りのないもの（ほかが全部ないときだけ）。
前の段に1つでもあれば、その段からだけ出す。今日の分が終わった行・完了を送っている最中の行・計測中の行は出さない。
ルーレットは解除の条件・ゲームの条件に入らない（services/gate はルーレットを読まない）。"""
from datetime import datetime
from pathlib import Path

import pytest

from app import config, crud, focus_api, gcal_sync, logic, policy_api, sheet_sync, widget_state
from app.services import gate, roulette_sheet, sheet_view

from .sheet_fake import TOKEN, FakeGas

NOON = datetime(2026, 12, 3, 12, 0)
TODAY = "2026-12-03"


def test_stage_boundaries_use_one_constant():
    assert config.ROULETTE_DEADLINE_DAYS == 7
    assert logic.roulette_stage(-3) == 1 and logic.roulette_stage(0) == 1 and logic.roulette_stage(7) == 1
    assert logic.roulette_stage(8) == 2 and logic.roulette_stage(None) == 2
    assert policy_api.get_policy()["roulette_deadline_days"] == 7


def _sheet(today=(), week=(), rest=()):
    return {"today": list(today), "week": list(week), "rest": list(rest)}


def test_must_first_only():
    sheet = _sheet(today=[{"id": "T1", "name": "ES", "reasons": ["期限切れ"]}])
    stage, cands, _ = logic.roulette_candidates(False, must=["履修登録"], items=[("期限切れ", False, -1)], sheet=sheet)
    assert stage == logic.STAGE_MUST and [c["title"] for c in cands] == ["履修登録"]
    assert logic.get_pool(False, must=["ES"], items=[("期限切れ", False, -1)]) == ["ES"]


def test_sheet_today_before_week_and_weights():
    sheet = _sheet(today=[{"id": "T1", "name": "期限切れのレポート", "reasons": ["期限切れ"]},
                          {"id": "T2", "name": "上限超え", "reasons": ["必要時間が上限超え"], "today_min": 120},
                          {"id": "T3", "name": "やる日", "reasons": ["やる日"]}],
                   week=[{"id": "T4", "name": "今週", "days_left": 2}])
    stage, cands, counts = logic.roulette_candidates(True, items=[("7日後", True, 7)], sheet=sheet)
    assert stage == logic.STAGE_TODAY
    assert {c["title"]: c["weight"] for c in cands} == {"期限切れのレポート": 3, "上限超え": 2, "やる日": 1}
    assert {c["title"]: c["sheet_task_id"] for c in cands} == {"期限切れのレポート": "T1", "上限超え": "T2", "やる日": "T3"}
    assert counts[logic.STAGE_WEEK] == 2   # 今週・7日後（出す段ではないが件数は返す）


def test_week_mixes_sheet_tier2_and_assignments_within_7_days():
    sheet = _sheet(week=[{"id": "T4", "name": "卒研", "days_left": 1}], rest=[{"id": "T9", "name": "先", "days_left": 20}])
    items = [("期限切れ", False, -2), ("7日後", True, 7), ("8日後", True, 8), ("期限なし", True, None)]
    stage, cands, _ = logic.roulette_candidates(False, items=items, sheet=sheet)
    assert stage == logic.STAGE_WEEK
    assert {c["title"]: c["weight"] for c in cands} == {"卒研": 3, "期限切れ": 3, "7日後": 3}   # 7日後は重点×3×1


def test_later_stage_only_with_deadline():
    sheet = _sheet(rest=[{"id": "T9", "name": "期末", "days_left": 11}, {"id": "T10", "name": "いつか", "days_left": None}])
    items = [("8日後", True, 8), ("期限なし", False, None)]
    stage, cands, _ = logic.roulette_candidates(False, items=items, sheet=sheet)
    assert stage == logic.STAGE_LATER
    assert {c["title"]: c["weight"] for c in cands} == {"期末": 1, "8日後": 3}
    pool = logic.get_pool(False, items=items, sheet=sheet)
    assert "期限なし" not in pool and "いつか" not in pool and logic.MOCK_EXAM_TITLE not in pool


def test_no_deadline_only_when_everything_else_is_empty():
    sheet = _sheet(rest=[{"id": "T10", "name": "いつか", "days_left": None}])
    stage, cands, _ = logic.roulette_candidates(False, items=[("期限なし", True, None)], sheet=sheet)
    assert stage == logic.STAGE_NO_DUE
    assert {c["title"]: c["weight"] for c in cands} == {"いつか": 1, "期限なし": 3, logic.MOCK_EXAM_TITLE: 1}
    stage, cands, _ = logic.roulette_candidates(True, items=[("期限なし", False, None)])
    assert [c["title"] for c in cands] == ["期限なし"]   # 模試を済ませたら出さない（今までどおり）


def test_same_name_once_in_earliest_stage_keeping_sheet_id():
    sheet = _sheet(week=[{"id": "T4", "name": "ゼミ発表", "days_left": 3}])
    _, cands, _ = logic.roulette_candidates(True, items=[("ゼミ発表", True, 3)], sheet=sheet)
    assert len(cands) == 1 and cands[0]["sheet_task_id"] == "T4" and cands[0]["weight"] == 6   # 重みは大きいほう
    sheet = _sheet(rest=[{"id": "T9", "name": "期末", "days_left": 20}])
    _, cands, counts = logic.roulette_candidates(True, items=[("期末", False, 2)], sheet=sheet)
    assert [(c["title"], c["stage"]) for c in cands] == [("期末", logic.STAGE_WEEK)] and counts[logic.STAGE_LATER] == 0


def test_same_name_sheet_rows_are_kept_by_id():
    """同じ段に同じ名前のシートの行が2つあっても、ID で区別して両方残す"""
    sheet = _sheet(today=[{"id": "T1", "name": "レポート", "reasons": ["やる日"]},
                          {"id": "T2", "name": "レポート", "reasons": ["締切が今日"]}])
    stage, cands, counts = logic.roulette_candidates(True, sheet=sheet)
    assert stage == logic.STAGE_TODAY and sorted(c["sheet_task_id"] for c in cands) == ["T1", "T2"]
    assert counts[logic.STAGE_TODAY] == 2


def test_assignment_with_same_name_merges_into_sheet_row_in_earlier_stage():
    """シートの行（3段目）とルーレット項目（7日以内）が同じ名前：シートの行を残し、先の段へ"""
    sheet = _sheet(rest=[{"id": "T9", "name": "期末", "days_left": 20}])
    stage, cands, counts = logic.roulette_candidates(True, items=[("期末", True, 2)], sheet=sheet)
    assert stage == logic.STAGE_WEEK and [(c["title"], c["sheet_task_id"], c["weight"]) for c in cands] == [("期末", "T9", 6)]
    assert counts[logic.STAGE_LATER] == 0


def test_live_names_hide_must_items_and_sheet_rows():
    """計測中の名前は、必須・ルーレット項目・シートの行のどれにも出さない"""
    stage, cands, _ = logic.roulette_candidates(True, must=["履修登録", "ES"], items=[("課題", False, 1)], live=["履修登録"])
    assert stage == logic.STAGE_MUST and [c["title"] for c in cands] == ["ES"]
    stage, cands, _ = logic.roulette_candidates(True, must=["ES"], items=[("課題", False, 1)], live=[" es "])
    assert stage == logic.STAGE_WEEK and [c["title"] for c in cands] == ["課題"]
    r = logic.roll_once({}, False, False, True, False, must=["ES"], items=[("課題", False, 1)], live=["ES"])
    assert r["勉強"] == "課題"


def test_empty_pool_message():
    assert logic.get_pool(mock_exam_done=True, items=[])[0].startswith("（勉強項目がありません")
    assert logic.roll_once({}, False, False, True, False, items=[])["sheet_task_id"] == ""


def test_roll_once_returns_sheet_id_of_picked_row():
    sheet = _sheet(today=[{"id": "T7", "name": "ES", "reasons": ["締切が今日"]}])
    r = logic.roll_once({}, False, False, True, False, items=[("ほか", False, 1)], sheet=sheet)
    assert r["勉強"] == "ES" and r["sheet_task_id"] == "T7"


# ---------- シートの行の除き方（services/roulette_sheet） ----------
def _row(tid, name, **kw):
    return {"id": tid, "name": name, "reasons": [], "today_min": None, "due": "", **kw}


def test_sheet_rows_skip_done_sending_reached_live_and_others():
    view = {"state": "ok", "today": TODAY, "today_tasks": [
        _row("T1", "開いている", due="2026-12-02", reasons=["期限切れ"]),
        _row("T2", "済み", done=True), _row("T3", "送っている", done=True, sending=True),
        _row("T4", "今日の分が終わった", today_min=60, reached=True), _row("T5", "計測中"),
        _row("T6", "ID で計測中"), _row("T7", "断られた", complete_refused=True), _row("T8", "保留", pending_done=True),
        _row("T9", "重なり", dup=True), _row("T10", "見つからない", missing=True), _row("T11", "")],
        "tier2": [_row("T20", "今週", due="2026-12-05"), _row("T21", "計測中")],
        "tier3": [_row("T30", "先", due="2026-12-20"), _row("T31", "締め切りなし")]}
    out = roulette_sheet.sheet_rows(view, live_names={"計測中"}, live_ids={"T6"})
    assert [r["id"] for r in out["today"]] == ["T1"] and out["today"][0]["days_left"] == -1
    assert [(r["id"], r["days_left"]) for r in out["week"]] == [("T20", 2)]
    assert [(r["id"], r["days_left"]) for r in out["rest"]] == [("T30", 17), ("T31", None)]


def test_stale_day_copy_goes_to_week_not_today():
    """その日の写しが古い（前の日の1段目）ときは ② に入れず、今週の段へ"""
    view = {"state": "ok", "today": TODAY, "day_stale": True, "today_tasks": [_row("T1", "昨日の1段目", due="2026-12-05")],
            "tier2": [_row("T2", "今週", due="2026-12-06")]}
    out = roulette_sheet.sheet_rows(view)
    assert out["today"] == [] and [r["id"] for r in out["week"]] == ["T1", "T2"]
    stage, cands, _ = logic.roulette_candidates(True, sheet=out)
    assert stage == logic.STAGE_WEEK and len(cands) == 2


@pytest.mark.parametrize("state", ["off", "not_set", "old_gas"])
def test_sheet_rows_empty_when_sheet_not_connected(state):
    view = {"state": state, "today": TODAY, "today_tasks": [_row("T1", "a")], "tier2": [_row("T2", "b")]}
    assert roulette_sheet.sheet_rows(view) == {"today": [], "week": [], "rest": []}


# ---------- API（作りものの Apps Script で写しを作ってから回す） ----------
@pytest.fixture()
def gas(db, monkeypatch, tmp_path, at_time):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    gcal_sync.reset_token_mismatch()
    widget_state.remember_sheet_pick("", "")
    at_time(NOON)
    crud.set_setting(db, "gcal_enabled", True)
    crud.set_setting(db, "gas_url", "https://script.google.com/macros/s/x/exec")
    crud.set_setting(db, "gas_token", TOKEN)
    db.commit()
    fake = FakeGas(TODAY)
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    yield fake
    gcal_sync.reset_token_mismatch()


def _refresh(db):
    sheet_sync.refresh(db, force=True)
    db.commit()


def test_roll_api_uses_sheet_today_and_choose_links_sheet_id(db, client, gas):
    gas.task("T001", "ES提出", reasons=["締切が今日"], due=TODAY)
    gas.task("T002", "卒研", tier=2, due="2026-12-06")
    _refresh(db)
    pool = client.get("/api/roulette/pool").json()
    assert pool["stage"] == logic.STAGE_TODAY and [i["title"] for i in pool["items"]] == ["ES提出"]
    assert {s["stage"]: s["count"] for s in pool["stages"]}[logic.STAGE_WEEK] == 1
    r = client.post("/api/roulette/roll").json()
    assert r["options"]["勉強"] == "ES提出" and r["options"]["sheet_task_id"] == "T001" and r["pool"]["stage"] == 2
    st = client.post("/api/roulette/choose", json={"category": "勉強", "task": "ES提出", "sheet_task_id": "T001"}).json()
    assert st["current_task"]["sheet_task_id"] == "T001"
    # 集中モードで計測中の行は出さない（2段目へ）
    assert [i["title"] for i in client.get("/api/roulette/pool").json()["items"]] == ["卒研"]


def test_roll_skips_row_measured_by_widget(db, client, gas, monkeypatch):
    gas.task("T001", "ES提出", reasons=["締切が今日"], due=TODAY)
    gas.task("T003", "レポート", reasons=["やる日"])
    _refresh(db)
    monkeypatch.setattr(widget_state.widget, "measuring", lambda now=None: True)
    monkeypatch.setattr(widget_state.widget, "task", "ES提出")
    assert [i["title"] for i in client.get("/api/roulette/pool").json()["items"]] == ["レポート"]


def test_must_measured_by_widget_is_not_rolled(db, client, gas, monkeypatch):
    """小窓で計測中の今日の必須は「次の1つ」に出さない（ほかの必須があればそれ、無ければ次の段）"""
    assert client.post("/api/todo/items", json={"kind": "must", "title": "履修登録"}).status_code == 200
    gas.task("T003", "レポート", reasons=["やる日"])
    _refresh(db)
    monkeypatch.setattr(widget_state.widget, "measuring", lambda now=None: True)
    monkeypatch.setattr(widget_state.widget, "task", "履修登録")
    pool = client.get("/api/roulette/pool").json()
    assert pool["stage"] == logic.STAGE_TODAY and [i["title"] for i in pool["items"]] == ["レポート"]


def test_reached_and_completed_rows_are_not_rolled(db, client, gas):
    gas.task("T001", "ES提出", reasons=["締切が今日"], due=TODAY)
    gas.task("T002", "卒研", tier=2, due="2026-12-06")
    _refresh(db)
    day = crud.get_setting(db, "sheet_day")
    day["done_today"] = ["T001"]   # アプリで完了にした
    crud.set_setting(db, "sheet_day", day)
    db.commit()
    assert sheet_view.view(db)["today_tasks"][0]["done"] is True
    assert [i["title"] for i in client.get("/api/roulette/pool").json()["items"]] == ["卒研"]


def test_gate_does_not_read_roulette(db, client, gas):
    """解除の条件・ゲームの条件はルーレットを読まない（回しても、シートの行があっても gate_state は同じ）"""
    src = (Path(gate.__file__)).read_text(encoding="utf-8")
    assert "roulette" not in src and "get_pool" not in src and "roll_once" not in src and "sheet" not in src.split("def gate_state")[1].split("\ndef ")[0]
    gas.task("T001", "ES提出", reasons=["締切が今日"], due=TODAY)
    before = gate.gate_state(db)
    _refresh(db)
    client.post("/api/roulette/roll")
    after = gate.gate_state(db)
    keys = ("tasks_done", "site_unlocked", "game_unlocked", "goal_met", "remaining")
    assert {k: before.get(k) for k in keys} == {k: after.get(k) for k in keys}
    assert focus_api.can_game(db) == after["game_unlocked"]
