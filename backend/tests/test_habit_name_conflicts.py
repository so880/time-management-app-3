"""習慣の名前の変更・追加で、同じ計測の分を2つの習慣の完了に使えないこと（2026-12-01 点検の指摘1）。

抜け道だったもの：
- 新しい向き：A を30分で完了 → A の名前を「B」に変える（記録を付け替え）→「B」を1分計る → B も完了
- 前からある向き：B の名前を「A」に変える →「A」を1分計る → B も完了（A の30分を使う）
決まり：その日に有効な別の習慣・必須・週単位と同じ名前（空白・全角半角の違いはそろえる）への変更と、同じ名前での追加は 409。
習慣を、今日すでに記録のある名前に変えることも 409。完了済みの習慣・名前がぶつかるときは記録を付け替えない。
すでに同じ名前の習慣が2つある古いデータでも落ちず、同じ記録は1つの習慣にしか数えない。
"""
from datetime import datetime

import pytest

from app import crud, models, sessions
from app.services import quota

DAY = "2026-12-01"
ALL_DAYS = list(range(7))


@pytest.fixture()
def now(at_time):
    return at_time(datetime(2026, 12, 1, 11, 0))


def _habit(db, title, start, end, enabled=True):
    it = models.TodoItem(kind="habit", title=title, weekdays="0,1,2,3,4,5,6", start=start, end=end, enabled=enabled,
                         created="2026-01-01 00:00:00")
    db.add(it)
    crud.set_setting(db, "todo_v1_migrated", True)
    db.commit()
    return it


def _body(title, start, end, kind="habit", enabled=True):
    return {"kind": kind, "title": title, "weekdays": ALL_DAYS if kind == "habit" else None,
            "start": start if kind == "habit" else "", "end": end if kind == "habit" else "", "enabled": enabled}


def _record(db, title, minutes, end_hm):
    end = datetime.strptime(f"{DAY} {end_hm}", "%Y-%m-%d %H:%M")
    sessions.record_session(db, category="勉強", content=title, minutes=minutes, end_ts=end.timestamp(), now=end)
    db.commit()


def _full(db, item):
    c = quota.completion(db, item.id, DAY)
    return c is not None and c.level == "full"


@pytest.fixture()
def ab(db, now):
    """A（10:00〜10:30、完了済み）と B（09:00〜09:30、まだ）"""
    a = _habit(db, "A", "10:00", "10:30")
    b = _habit(db, "B", "09:00", "09:30")
    _record(db, "A", 30, "10:30")
    assert _full(db, a) and not _full(db, b)
    return a, b


def test_rename_done_habit_to_other_habit_name_is_refused(db, client, ab):
    a, b = ab
    r = client.put(f"/api/todo/items/{a.id}", json=_body("B", "10:00", "10:30"))
    assert r.status_code == 409 and "同じ名前" in r.json()["detail"]
    _record(db, "B", 1, "10:45")
    assert not _full(db, b)


def test_rename_open_habit_to_done_habit_name_is_refused(db, client, ab):
    """前からある向き（B の名前を「A」に変えて1分計る）も断る"""
    a, b = ab
    r = client.put(f"/api/todo/items/{b.id}", json=_body("A", "09:00", "09:30"))
    assert r.status_code == 409
    _record(db, "B", 1, "10:45")
    assert not _full(db, b)


@pytest.mark.parametrize("variant", ["Ａ", " A ", "a"])
def test_width_space_and_case_variants_conflict(db, client, ab, variant):
    a, b = ab
    assert client.put(f"/api/todo/items/{b.id}", json=_body(variant, "09:00", "09:30")).status_code == 409
    assert client.post("/api/todo/items", json=_body(variant, "12:00", "12:30")).status_code == 409


def test_order_swapped_rename_cannot_reuse_old_logs(db, client, ab):
    """A を「C」に変えてから、B を「A」に変える：A の古い記録（30分）を B に使わせない"""
    a, b = ab
    assert client.put(f"/api/todo/items/{a.id}", json=_body("C", "10:00", "10:30")).status_code == 200
    assert _full(db, a)   # 完了は ID で残る（記録は付け替えない）
    r = client.put(f"/api/todo/items/{b.id}", json=_body("A", "09:00", "09:30"))
    assert r.status_code == 409 and "今日すでに" in r.json()["detail"]
    _record(db, "B", 1, "10:45")
    assert not _full(db, b)
    assert quota.habit_minutes_on(db, DAY).get("C", 0) == 0   # 完了済みの習慣の名前の変更では記録を動かさない


def test_shifting_time_window_does_not_help(db, client, ab):
    a, b = ab
    assert client.put(f"/api/todo/items/{b.id}", json=_body("B", "08:00", "08:30")).status_code == 200
    assert client.put(f"/api/todo/items/{b.id}", json=_body("A", "08:00", "08:30")).status_code == 409
    assert client.put(f"/api/todo/items/{a.id}", json=_body("B", "07:00", "07:30")).status_code == 409


def test_disable_and_reenable_cannot_make_duplicates(db, client, now):
    a = _habit(db, "A", "10:00", "10:30", enabled=False)
    # 無効の習慣と同じ名前でも作れない（有効に戻したときに同じ名前が2つにならないように）
    assert client.post("/api/todo/items", json=_body("A", "12:00", "12:30")).status_code == 409
    c = _habit(db, "C", "12:00", "12:30")
    assert client.put(f"/api/todo/items/{c.id}", json=_body("A", "12:00", "12:30")).status_code == 409
    # 古いデータで同じ名前が2つあるとき、無効の方を有効に戻すのは断る
    legacy = _habit(db, "C", "13:00", "13:30", enabled=False)
    r = client.put(f"/api/todo/items/{legacy.id}", json=_body("C", "13:00", "13:30", enabled=True))
    assert r.status_code == 409
    assert a.enabled is False


def test_must_and_periodic_names_conflict_with_habits(db, client, now):
    _habit(db, "SPI", "10:00", "10:30")
    assert client.post("/api/todo/items", json=_body("SPI", "", "", kind="must")).status_code == 409
    assert client.post("/api/todo/items", json={"kind": "periodic", "title": "ＳＰＩ", "every_days": 7}).status_code == 409
    r = client.post("/api/todo/items", json=_body("英語", "", "", kind="must"))
    assert r.status_code == 200
    assert client.post("/api/todo/items", json=_body("英語", "14:00", "14:30")).status_code == 409


def test_new_habit_with_unique_name_is_fine_and_rename_while_timing_still_moves_logs(db, client, now):
    it = _habit(db, "SPI", "10:00", "10:30")
    _record(db, "SPI", 10, "10:10")
    assert client.put(f"/api/todo/items/{it.id}", json=_body("SPI演習", "10:00", "10:30")).status_code == 200
    _record(db, "SPI", 20, "10:30")   # 小窓は古い名前で記録してくる
    assert quota.habit_minutes_on(db, DAY).get("SPI演習") == 30 and _full(db, it)


def test_legacy_duplicate_habits_do_not_crash_and_count_once(db, client, now):
    """すでに同じ名前の習慣が2つある古いデータ：落ちない。同じ記録は1つの習慣にしか完了を付けない"""
    x = _habit(db, "読書", "09:00", "09:30")
    y = _habit(db, "読書", "10:00", "10:30")
    assert client.get("/api/todo/today").status_code == 200
    _record(db, "読書", 30, "10:30")
    assert _full(db, x) and not _full(db, y)
    assert client.get("/api/gate/status").json()["tasks_done"] is False


def test_habit_renames_cannot_be_written_from_settings(db, client, now):
    r = client.put("/api/settings", json={quota.KEY_RENAMES: {"date": DAY, "map": {"英語": "SPI"}}})
    assert r.status_code == 423
    assert crud.get_setting(db, quota.KEY_RENAMES) in (None, {}, "")


@pytest.mark.parametrize("title", ["読書", " 読書 "])
def test_new_habit_named_like_todays_logs_is_refused(db, client, now, title):
    """今日すでに記録のある名前で習慣を新しく作らない（作った時点で今日の記録で完了になってしまうため。2026-12-03）"""
    _record(db, "読書", 30, "10:30")
    r = client.post("/api/todo/items", json=_body(title, "10:00", "10:30"))
    assert r.status_code == 409 and "記録" in r.json()["detail"]
    assert not db.query(models.TodoItem).filter(models.TodoItem.kind == "habit").all()


def test_new_habit_width_variant_of_todays_logs_is_refused(db, client, now):
    _record(db, "SPI", 30, "10:30")
    assert client.post("/api/todo/items", json=_body("ｓｐｉ", "10:00", "10:30")).status_code == 409


def test_new_habit_named_like_yesterdays_logs_is_fine_next_day(db, client, at_time):
    """見るのは今日の記録だけ：翌日は同じ名前で作れる"""
    at_time(datetime(2026, 12, 1, 11, 0))
    _record(db, "読書", 30, "10:30")
    assert client.post("/api/todo/items", json=_body("読書", "10:00", "10:30")).status_code == 409
    at_time(datetime(2026, 12, 2, 9, 0))
    r = client.post("/api/todo/items", json=_body("読書", "10:00", "10:30"))
    assert r.status_code == 200
    it = db.get(models.TodoItem, r.json()["id"])
    c = quota.completion(db, it.id, "2026-12-02")
    assert c is None or c.level != "full"


def test_new_must_or_periodic_named_like_todays_logs_is_still_fine(db, client, now):
    """必須・週単位は記録の分では完了にならないので、今日の記録と同じ名前でも作れる"""
    _record(db, "読書", 30, "10:30")
    assert client.post("/api/todo/items", json=_body("読書", "", "", kind="must")).status_code == 200
