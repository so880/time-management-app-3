"""「疲れた」ボタン（2026-12-03 依頼者の決定 5。版7 fatigue_marks）：計測中に押すと、項目・始めてからの分・その時点の数えた分を残す。
タイマーは止めない。押しまちがいは消せる。計測していなければ 409。集計（何分くらいで疲れるか・やることごと）"""
from datetime import datetime, timedelta

from app import crud, models, schemas, widget_state

NOON = datetime(2026, 12, 3, 12, 0)


def _widget_running(task, started, now):
    widget_state.widget.reset()
    widget_state.widget.update(schemas.WidgetPing(running=True, task=task, elapsed_sec=int(now - started),
                                                  started_at=started), now)


def test_mark_while_widget_running_keeps_timer(db, client, at_time):
    at_time(NOON)
    _widget_running("レポート", NOON.timestamp() - 47 * 60, NOON.timestamp())
    widget_state.remember_sheet_pick("レポート", "T001")
    r = client.post("/api/fatigue")
    assert r.status_code == 200
    body = r.json()
    assert (body["task"], body["elapsed_min"], body["sheet_task_id"], body["source"]) == ("レポート", 47, "T001", "widget")
    assert widget_state.widget.running is True                # タイマーは止めない
    assert widget_state.take_sheet_pick("レポート") == ("T001", "sheet_row")   # 記録のための ID は残っている
    # 押しまちがいを消す
    assert client.delete(f"/api/fatigue/{body['id']}").status_code == 200
    assert db.query(models.FatigueMark).count() == 0
    assert client.delete(f"/api/fatigue/{body['id']}").status_code == 404
    widget_state.widget.reset()


def test_mark_in_focus_mode(db, client, at_time):
    at_time(NOON)
    widget_state.widget.reset()
    crud.update_state(db, {"page": "active", "start_time": NOON.timestamp() - 30 * 60,
                           "current_task": {"カテゴリ": "勉強", "タスク": "数学", "duration": 25, "mustdo": False,
                                            "sheet_task_id": "T009"}})
    db.commit()
    body = client.post("/api/fatigue").json()
    assert (body["source"], body["task"], body["elapsed_min"], body["sheet_task_id"]) == ("app", "数学", 30, "T009")
    assert crud.focus_view(db)["page"] == "active"


def test_not_measuring_is_409(db, client, at_time):
    at_time(NOON)
    widget_state.widget.reset()
    assert client.post("/api/fatigue").status_code == 409
    assert db.query(models.FatigueMark).count() == 0


def test_summary_median_and_by_task(db, client, at_time):
    from app.services import fatigue
    at_time(NOON)
    for task, mins, day in (("レポート", 40, 0), ("レポート", 60, 1), ("数学", 25, 2), ("数学", 35, 40)):
        ts = (NOON - timedelta(days=day)).timestamp()
        fatigue.add(db, ts=ts, source="widget", task=task, started_ts=ts - mins * 60, credited_min=mins - 5)
    db.commit()
    s = client.get("/api/fatigue").json()
    assert s["count"] == 3                         # 30日より前（40日前）は入れない
    assert s["median_elapsed"] == 40
    assert [(t["task"], t["count"], t["median_elapsed"]) for t in s["by_task"]] == [("レポート", 2, 50), ("数学", 1, 25)]
    assert sum(s["by_hour"]) == 3 and s["by_hour"][12] == 3
    assert client.get("/api/fatigue?days=60").json()["count"] == 4


def test_remote_cannot_mark_or_delete(db, client):
    h = {"Tailscale-User-Login": "someone@example.com"}
    assert client.post("/api/fatigue", headers=h).status_code == 403
    assert client.delete("/api/fatigue/1", headers=h).status_code == 403
