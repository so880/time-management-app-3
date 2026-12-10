"""制限中に「解放条件を減らす」操作ができないことのテスト（2026-11-06）。インメモリSQLite。

- /api/settings から本体専用のキー（gate_today・承認された解除など）を書けない
- /api/state から勉強時間・確定済みの目標を書き換えられない
- 制限中は 習慣の削除・無効化・曜日を減らす・時間帯を短くする・まだ終わっていない今日の必須の削除 ができない
- 追加・延長・名前の変更はいつでもできる。ノルマが全部終わっていれば自由
"""

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import clock, crud, focus_api, gate_api, models, schemas, todo_api
from app.services import gate, google_events, quota


@pytest.fixture()
def db(empty_db, today):
    s = empty_db
    wd = clock.today().weekday()
    gate.ensure_gate_defaults(s)
    s.add(models.TodoItem(kind="must", title="ES提出", date=today, enabled=True, created=""))
    s.add(models.TodoItem(kind="habit", title="英語", weekdays=f"{wd},{(wd + 1) % 7}", start="10:00", end="11:00",
                          enabled=True, created=""))
    crud.set_setting(s, todo_api.DAY_SETUP_KEY, today)   # 「今日を始める」は済み
    gate.publish_gate(s)   # gate_today を書く（未完了＝制限中）
    s.commit()
    return s


def _habit(db):
    return db.query(models.TodoItem).filter_by(kind="habit").one()


def _must(db):
    return db.query(models.TodoItem).filter_by(kind="must").one()


def _body(item, **over):
    d = dict(kind=item.kind, title=item.title, weekdays=[int(w) for w in (item.weekdays or "").split(",") if w],
             start=item.start or "", end=item.end or "", every_days=0, min_action="", enabled=True)
    d.update(over)
    return todo_api.ItemBody(**d)


def _locked(fn, *a):
    with pytest.raises(HTTPException) as e:
        fn(*a)
    assert e.value.status_code == 423


# ---------- 設定 ----------
def test_protected_settings_cannot_be_written(db, today):
    TODAY = today
    forged = {"date": TODAY, "tasks_done": True, "game_unlocked": True, "site_unlocked": True,
              "updated": clock.now().strftime("%Y-%m-%d %H:%M:%S")}
    for chg in ({"gate_today": forged},
                {"emergency_unlock_day": {"date": TODAY, "gates": "game+site", "start": "00:00", "end": "23:59"}},
                {"block_off_date": TODAY},
                {"habit_options": {"英語": {"record_only": True}}},
                {"presence_rate_min": {"value": 0}}):
        _locked(gate_api.check_settings_change, db, chg)
    # 今と同じ値を送り返すのは問題ない（画面が設定を丸ごと送る場合）
    cur = crud.get_all_settings(db)
    gate_api.check_settings_change(db, {"gate_today": cur.get("gate_today")})


# ---------- 今日の状態 ----------
def test_state_patch_only_page_and_target(db):
    with pytest.raises(ValidationError):                       # 画面から変えられない項目は 422
        schemas.StatePatch(study_time_total=999)
    with pytest.raises(HTTPException) as e:
        focus_api.patch_state(schemas.StatePatch(target_value=10), db)   # 下限より小さい目標
    assert e.value.status_code == 422
    P = schemas.StatePatch
    focus_api.patch_state(P(target_value=120, target_locked=True), db)
    _locked(focus_api.patch_state, P(target_value=60), db)      # 確定後は変えられない
    _locked(focus_api.patch_state, P(target_locked=False), db)  # 確定の取り消し不可
    assert focus_api.patch_state(P(page="dashboard"), db)["page"] == "dashboard"


# ---------- やること ----------
def test_locked_habit_cannot_be_weakened(db):
    h = _habit(db)
    _locked(todo_api.update_item, h.id, _body(h, enabled=False), db)
    _locked(todo_api.update_item, h.id, _body(h, end="10:30"), db)            # 短くする
    _locked(todo_api.update_item, h.id, _body(h, weekdays=[clock.today().weekday()]), db)   # 曜日を減らす
    _locked(todo_api.update_item, h.id, _body(h, kind="periodic"), db)        # 種類を変える
    _locked(todo_api.delete_item, h.id, db)
    from app import life_habits
    _locked(life_habits.delete_habit, "英語", db)
    # 延ばす・名前を変えるのは通る
    todo_api.update_item(h.id, _body(h, end="11:30"), db)
    todo_api.update_item(h.id, _body(h, title="英語（リスニング）", end="11:30"), db)


def test_locked_must_cannot_be_removed(db):
    m = _must(db)
    _locked(todo_api.delete_item, m.id, db)
    _locked(quota.replace_must_titles, db, [])
    _locked(todo_api.update_item, m.id, _body(m, enabled=False), db)
    # 追加はできる（既存を残したまま）
    quota.replace_must_titles(db, ["ES提出", "面接準備"])
    db.commit()
    assert {x.title for x in db.query(models.TodoItem).filter_by(kind="must")} == {"ES提出", "面接準備"}


def test_first_day_setup_can_replace_must(db):
    crud.set_setting(db, todo_api.DAY_SETUP_KEY, "2000-01-01")   # 今日はまだ「今日を始める」前
    db.commit()
    out = todo_api.confirm_day_setup(todo_api.DaySetupBody(rows=[]), db)   # その日の最初の確定だけは入れ替えられる
    assert out["done"] is True
    assert db.query(models.TodoItem).filter_by(kind="must").count() == 0


def test_must_replace_before_day_setup_is_still_locked(db):
    """「今日を始める」の前でも、貼り付け欄・制限タブからの差し替えで未完了の必須は消せない（2026-11-08 強化）"""
    crud.set_setting(db, todo_api.DAY_SETUP_KEY, "2000-01-01")
    db.commit()
    _locked(quota.replace_must_titles, db, [])
    _locked(todo_api.replace_must, "", db)
    _locked(gate_api.set_config, gate_api.ConfigBody(required=[]), db)
    db.rollback()
    assert db.query(models.TodoItem).filter_by(kind="must").count() == 1


def test_second_day_setup_cannot_remove_unfinished_must(db):
    """2回目の「今日を始める」（画面を開き直して確定）では、制限中は未完了の必須を消せない"""
    _locked(todo_api.confirm_day_setup, todo_api.DaySetupBody(rows=[]), db)


def test_free_when_quota_done(db, monkeypatch):
    monkeypatch.setattr(quota, "quota_done_now", lambda db: True)
    h = _habit(db)
    todo_api.update_item(h.id, _body(h, enabled=False), db)
    todo_api.delete_item(h.id, db)
    quota.replace_must_titles(db, [])


def test_forged_gate_today_does_not_unlock_edits(db):
    """制限中かどうかは、やることの完了記録からその場で数える（gate_today の値は見ない）"""
    gt = dict(crud.get_all_settings(db)["gate_today"], tasks_done=True)
    crud.set_setting(db, "gate_today", gt)
    db.commit()
    assert quota.quota_done_now(db) is False
    _locked(todo_api.delete_item, _must(db).id, db)


def test_switch_off_stamps_today_and_resets_next_day(db, today):
    from app import policy
    chg = gate_api.stamp_switches({"block_enabled": False})
    assert chg == {"block_enabled": False, "block_off_date": today}
    assert gate_api.stamp_switches({"site_block_enabled": True})["site_block_off_date"] == ""
    # 前の日にオフにしたもの → publish_gate（60秒ごと・書く API の最後）がオンに戻す
    crud.set_setting(db, "block_enabled", False)
    crud.set_setting(db, "block_off_date", "2000-01-01")
    db.commit()
    assert gate.gate_state(db)["enabled"] is True        # 読むだけの判定でも有効として扱う
    assert crud.get_setting(db, "block_enabled") is False    # 読むだけでは書き戻さない
    gate.publish_gate(db)
    db.commit()
    s = crud.get_all_settings(db)
    assert s["block_enabled"] is True and policy.block_active(s, "game")


def test_calendar_exemption_caps_length_but_not_count(db, monkeypatch):
    created = "2000-01-01T00:00:00"
    events = [{"title": f"株式会社テスト 面接{i}", "allday": False, "start": f"{9 + i}:00", "end": f"{9 + i}:30",
               "created": created, "recurring": False, "ownedByMe": True} for i in range(5)]                       # 同じ週に5件でも全部対象
    events.append({"title": "インターン（終日相当）", "allday": False, "start": "09:00", "end": "18:00",
                   "created": created, "recurring": False, "ownedByMe": True})                                     # 180分を超えるものは対象外
    monkeypatch.setattr(google_events, "google_events_for", lambda db, d: events)
    ws = gate.exemption_windows(db, clock.today_str())
    assert len([w for w in ws if "面接" in w["title"]]) == 5
    assert not any("インターン" in w["title"] for w in ws)


def test_new_must_relocks_workers_immediately(db, today):
    """必須を足したら、その場で gate_today も「未完了」になる（60秒待たない）"""
    todo_api.check_item(todo_api.CheckBody(item_id=_must(db).id), db)
    db.query(models.TodoItem).filter_by(kind="habit").delete()
    gate.publish_gate(db)
    db.commit()
    assert crud.get_setting(db, "gate_today")["tasks_done"] is True
    todo_api.create_item(todo_api.ItemBody(kind="must", title="追加の必須"), db)
    assert crud.get_setting(db, "gate_today")["tasks_done"] is False


def test_check_past_must_uses_its_own_date(db, today):
    """昨日の必須を完了にすると、昨日の日付で記録する（今日の日付で記録しない）"""
    y = clock.shift_day(today, -1)
    db.add(models.TodoItem(kind="must", title="昨日のES", date=y, enabled=True, created=""))
    db.commit()
    it = db.query(models.TodoItem).filter_by(title="昨日のES").one()
    todo_api.check_item(todo_api.CheckBody(item_id=it.id), db)
    assert quota.completion(db, it.id, y) is not None
    assert quota.completion(db, it.id, today) is None


def test_habit_api_validation(db):
    """習慣の登録：曜日の範囲外・時刻の形・開始＝終了は 422"""
    from app import life_habits
    with pytest.raises(ValidationError):
        life_habits.HabitBody(title="x", start="10:00", end="11:00", weekdays=[7, 9])
    with pytest.raises(ValidationError):
        life_habits.HabitBody(title="x", start="25:00", end="11:00", weekdays=[1])
    with pytest.raises(HTTPException) as e:
        life_habits.create_habit(life_habits.HabitBody(title="x", start="10:00", end="10:00", weekdays=[1]), db)
    assert e.value.status_code == 422
    with pytest.raises(ValidationError):
        todo_api.ItemBody(kind="weird", title="x")
    with pytest.raises(ValidationError):
        todo_api.CheckBody(item_id=1, level="half")
