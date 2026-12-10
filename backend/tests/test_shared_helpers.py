"""整理で切り出した共通部品のテスト：settings の1キー読み書き・Google 連携の設定の確かめ方・
期限までの日数・メール取り込みの重複ガード。インメモリSQLiteだけを使う（実データ・実メールに触れない）"""
from datetime import date, datetime, timedelta
from email.message import EmailMessage

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import clock, crud, gcal_sync, mail_import, models
from app.services import habit_options, quota

# DB は conftest の db（インメモリ）


# ---------- settings ----------
def test_get_setting_and_merge_setting(db):
    assert crud.get_setting(db, "nothing") is None
    assert crud.get_setting(db, "nothing", 5) == 5
    crud.set_setting(db, "gcal_status", {"a": 1, "b": 2})
    db.commit()
    out = crud.merge_setting(db, "gcal_status", b=None, c="x")
    assert out == {"a": 1, "b": None, "c": "x"}
    assert crud.get_all_settings(db)["gcal_status"] == {"a": 1, "b": None, "c": "x"}
    # まだない状態のキーにも書ける
    crud.merge_setting(db, "mail_status", error="e")
    assert crud.get_setting(db, "mail_status") == {"error": "e"}


# ---------- Google 連携 ----------
def test_gas_target_and_configured():
    assert gcal_sync._gas_target({"gas_url": " https://x ", "gas_token": " t "}) == ("https://x", "t")
    with pytest.raises(HTTPException) as e:
        gcal_sync._gas_target({"gas_url": "https://x", "gas_token": ""})
    assert e.value.status_code == 400 and "SETUP_GOOGLE_SYNC" in e.value.detail
    with pytest.raises(HTTPException) as e:
        gcal_sync._gas_target({}, gcal_sync.GAS_MISSING)
    assert e.value.detail == "Apps ScriptのURLとトークンを設定してください"
    assert gcal_sync._configured({"gcal_enabled": True, "gas_url": "u", "gas_token": "t"})
    assert not gcal_sync._configured({"gcal_enabled": False, "gas_url": "u", "gas_token": "t"})
    assert not gcal_sync._configured({"gcal_enabled": True, "gas_url": "u"})


def test_days_left_and_icon():
    from app import clock
    from app.life_assignments import tag_icon
    today = date(2026, 11, 8)
    assert clock.days_until("2026-11-10", today) == 2
    assert clock.days_until("2026-11-01", today) == -7
    assert clock.days_until("いつか", today) is None
    assert tag_icon("就活") == "💼"
    assert tag_icon(None) == "📌"
    assert tag_icon("その他") == "📌"
    assert tag_icon("自作タグ") == "📌"


def test_build_events_sections_follow_settings(db):
    db.add(models.Assignment(title="レポート", due_date=(clock.today() + timedelta(days=2)).isoformat(),
                             progress=10, category="大学", note="メモ", enabled=True, created="2026-11-01 00:00:00"))
    db.commit()
    for key in ("gcal_send_board", "gcal_send_today", "gcal_send_jobs", "gcal_send_events"):
        crud.set_setting(db, key, False)
    crud.set_setting(db, "gcal_class_mode", "none")
    db.commit()
    events, start, end = gcal_sync.build_events(db, days=7)
    assert [e["key"] for e in events] == [f"asg-{1}"]
    assert events[0]["allday"] and events[0]["desc"] == "進捗 10%\nメモ: メモ"
    crud.set_setting(db, "gcal_send_board", True)
    db.commit()
    board = gcal_sync.build_events(db, days=7)[0][-1]
    assert board["key"] == "asg-board" and "🎓 レポート｜10%｜あと2日" in board["desc"]


# ---------- メール取り込み ----------
class _FakeBox:
    def __init__(self, msgs):
        self.msgs = msgs

    def uid(self, cmd, uids, _what):
        assert cmd == "fetch"
        out = []
        for u in uids.split(","):
            out.append((f"{u} (BODY[]".encode(), self.msgs[int(u)].as_bytes()))
            out.append(b")")
        return "OK", out


def _mail(sender, amount, shop):
    m = EmailMessage()
    m["From"] = f"カード <info@{sender}>"
    m["Subject"] = "ご利用のお知らせ"
    m["Date"] = "Sat, 07 Nov 2026 10:00:00 +0900"
    m.set_content(f"ご利用日：2026/11/07\nご利用先：{shop}\nご利用金額：{amount}円\n")
    return m


def test_import_uids_skips_other_senders_and_duplicates(db):
    from app import money_api
    money_api.ensure_money_defaults(db)
    db.add(models.MoneyEntry(kind="spend", date="2026-11-07", amount=500.0, category="食費", detail="セブン",
                             created_at=0))
    db.commit()
    box = _FakeBox({1: _mail("vpass.ne.jp", 500, "セブン"),      # すでにある
                    2: _mail("vpass.ne.jp", 1200, "ユニクロ"),
                    3: _mail("example.com", 999, "関係ない")})
    settings = crud.get_all_settings(db)
    seen = []
    checked, added, unparsed = mail_import._import_uids(box, db, [1, 2, 3], ["vpass.ne.jp"], settings,
                                                        progress=lambda d, t, a: seen.append((d, t, a)))
    db.commit()
    assert (checked, added, unparsed) == (2, 1, [])
    assert seen == [(3, 3, 1)]
    rows = [r for r in money_api.all_entries(db) if r.source == "mail"]
    assert [(r.detail, r.amount, r.category) for r in rows] == [("ユニクロ", 1200.0, "衣服")]
    crud.merge_setting(db, "mail_status", added_total=4)
    assert mail_import._added_total(db, 1) == 5


# ---------- やること・在席 ----------
def test_todo_mark_done_and_weekdays(db):
    it = models.TodoItem(kind="must", title="ES", date="2026-11-08", enabled=True, created="2026-11-08 00:00:00")
    db.add(it)
    db.commit()
    quota.mark_done(db, it.id, "2026-11-08", "min")
    quota.mark_done(db, it.id, "2026-11-08", "min")   # 二重にしない
    assert quota.completion(db, it.id, "2026-11-08").level == "min"
    quota.mark_done(db, it.id, "2026-11-08", "full")  # 着手 → 完了に格上げ
    quota.mark_done(db, it.id, "2026-11-08", "min")   # 完了は下げない
    db.commit()
    rows = db.query(models.TodoCompletion).all()
    assert [(r.date, r.level) for r in rows] == [("2026-11-08", "full")]
    db.delete(it)   # 完了記録は外部キーの ON DELETE CASCADE で一緒に消える
    db.commit()
    assert db.query(models.TodoCompletion).count() == 0 and db.query(models.TodoItem).count() == 0
    assert quota.join_weekdays([4, 0, "2", 0]) == "0,2,4"
    assert quota.join_weekdays([]) == ""


def test_todo_item_fields_clear_columns_of_other_kinds():
    from app import todo_api
    body = todo_api.ItemBody(kind="periodic", title=" 洗濯 ", weekdays=[1], start="09:00", end="10:00",
                             every_days=3, min_action=" 1枚 ")
    assert todo_api._item_fields(body) == {
        "kind": "periodic", "title": "洗濯", "weekdays": "1", "start": "", "end": "",
        "every_days": 3, "min_action": "1枚", "enabled": True}
    with pytest.raises(ValidationError):   # 負の間隔は 422（以前は 0 に直していた）
        todo_api.ItemBody(kind="periodic", title="洗濯", every_days=-3)
    body = todo_api.ItemBody(kind="habit", title="SPI", weekdays=[], start="09:00", end="10:00")
    f = todo_api._item_fields(body)
    assert (f["weekdays"], f["start"], f["end"], f["every_days"]) == (None, "09:00", "10:00", None)


def test_presence_minutes_helpers():
    from app import presence_api
    # 在席率だけで完了にする道（need_present_minutes）は 2026-11-10 に無くした（タイマー ∩ 席にいた分で数える）
    assert not hasattr(habit_options, "need_present_minutes")
    assert presence_api._minutes_between("23:58", "00:01") == ["23:58", "23:59", "00:00"]
    assert presence_api._minutes_between("10:00", "10:02") == ["10:00", "10:01"]


# ---------- 特例の種類・家計の AI 判定の文 ----------
def test_is_exempt_kind():
    from app import policy
    assert policy.is_exempt_kind("A社 二次面接")
    assert policy.is_exempt_kind("gd練習会")          # 大文字・小文字を区別しない
    assert not policy.is_exempt_kind("歯医者")
    assert not policy.is_exempt_kind(None)


def test_ai_judge_prompts_and_result(db, monkeypatch):
    from app import money_api
    money_api.ensure_money_defaults(db)
    db.add_all([
        models.MoneyEntry(kind="spend", date="2026-11-01", amount=800, category="衣服", detail="靴下", created_at=1),
        models.MoneyEntry(kind="wish", date="2026-11-05", amount=5000, category="衣服", detail="コート", need="want",
                          want_level=4, created_at=2),
    ])
    db.commit()
    sent = []
    replies = iter(['{"recommendation":"hold","advice":"待とう"}', '{"validity":"low","advice":"安い"}'])
    monkeypatch.setattr(money_api, "call_ai", lambda _db, system, user, n=500, model=None:
                        sent.append(user) or next(replies))
    out = money_api.ai_judge(2, db)
    assert (out["recommendation"], out["advice"]) == ("hold", "待とう")
    assert "- 名前: コート" in sent[0] and "同カテゴリの通常支出の平均は" in sent[0]
    out = money_api.ai_judge(1, db)
    assert out["validity"] == "low"
    assert sent[1].startswith("判定対象の記録:\n- 種類: 通常の支出\n- 金額: ")
    assert "同じカテゴリの過去の記録: なし" in sent[1]


def test_one_now_source(frozen_now):
    """本体の「今」は clock.now だけ（UNIX 秒の clock.timestamp も一緒に止まる）。時刻の形の確認は policy.norm_hm だけ"""
    at = frozen_now(datetime(2026, 11, 10, 9, 30))
    assert clock.timestamp() == at.timestamp() and clock.today_str() == "2026-11-10"
    assert not hasattr(clock, "norm_hm")


def test_corrupt_setting_row_is_skipped_but_restrictions_fail_safe(db, today):
    """壊れた設定の行があっても全体を読める。制限に関わるキーは制限する側の値になる"""
    from app import policy
    db.add(models.Setting(key="ui_theme", value="{壊れた"))
    db.add(models.Setting(key="gate_today", value="{壊れた"))
    db.add(models.Setting(key="day_setup_date", value="[壊れた"))
    crud.set_setting(db, "block_enabled", True)
    db.commit()
    s = crud.get_all_settings(db)
    assert "ui_theme" not in s and s["block_enabled"] is True
    assert s["gate_today"] == {} and policy.worker_unlocked(s, "site", clock.now()) is False
    assert s["day_setup_date"] == today
    assert crud.get_setting(db, "ui_theme", "dark") == "dark"
    assert crud.get_setting(db, "gate_today") == {}
