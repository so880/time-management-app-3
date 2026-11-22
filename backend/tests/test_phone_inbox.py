"""iPhone の受け取り箱の取り込み（phone_inbox）と、Apps Script との通信（gcal_sync）のテスト。
Apps Script には繋がない（gcal_sync._post_gas を差し替える）。

- 取り込んだ記録は二重に入らない（ts の印）。失敗した記録の後ろの記録を取り込んでも phone_last_ts は越えない
- 失敗はやり直し、PHONE_MAX_TRIES 回で諦めて先へ進む。失敗は gcal_status.phone_failed に残る
- 課題メモの照合は名前が同じ → 似ている（短すぎる部分一致では別の項目に書かない）
- つながらないときは 502（他の Google 連携と同じ）。カレンダーへの同期は「作れた件数」を記録する
"""
import time

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import crud, gcal_sync, http_json, models, phone_inbox
from app.services import quota


def _study(ts, minutes=30, task="英語"):
    return {"ts": ts, "task": task, "minutes": minutes}


def _logs(db):
    return [(r.content, r.minutes) for r in db.execute(select(models.ActivityLog).order_by(models.ActivityLog.id)).scalars()]


def test_items_are_imported_once(db):
    arr = [_study(1000.5), _study(1001.25, 10)]
    assert phone_inbox.import_items(db, arr).added == 2
    assert phone_inbox.import_items(db, arr).added == 0          # 同じ箱をもう一度読んでも増えない
    assert crud.get_setting(db, "phone_last_ts") == 1001.25
    assert len(_logs(db)) == 2


def test_failed_item_holds_last_ts_and_is_retried(db, monkeypatch):
    real = phone_inbox.import_one
    broken = {"on": True}

    def flaky(db_, item, ts, settings):
        if ts == 2000 and broken["on"]:
            raise RuntimeError("一時的な失敗")
        return real(db_, item, ts, settings)
    monkeypatch.setattr(phone_inbox, "import_one", flaky)
    arr = [_study(1999), _study(2000), _study(2001)]
    r = phone_inbox.import_items(db, arr)
    assert r.added == 2 and len(r.failed) == 1
    assert crud.get_setting(db, "phone_last_ts") == 1999        # 失敗した 2000 を越えない
    assert crud.get_setting(db, "phone_done_ts") == [2001]      # 2001 は取り込み済みとして覚える
    failed = crud.get_setting(db, "gcal_status")["phone_failed"]
    assert failed[0]["ts"] == 2000 and failed[0]["tries"] == 1
    # 次の回：2001 は二重に入らず、直った 2000 が入る
    broken["on"] = False
    r = phone_inbox.import_items(db, arr)
    assert r.added == 1 and r.failed == []
    assert crud.get_setting(db, "phone_last_ts") == 2001
    assert crud.get_setting(db, "phone_done_ts") == []
    assert crud.get_setting(db, "gcal_status")["phone_failed"] == []
    assert len(_logs(db)) == 3


def test_gives_up_after_max_tries(db, monkeypatch):
    monkeypatch.setattr(phone_inbox, "PHONE_MAX_TRIES", 2)

    def always_fail(db_, item, ts, settings):
        if ts == 3000:
            raise ValueError("壊れた記録")
        return True
    monkeypatch.setattr(phone_inbox, "import_one", always_fail)
    arr = [{"ts": 3000}, {"ts": 3001}]
    phone_inbox.import_items(db, arr)
    assert not crud.get_setting(db, "phone_last_ts")             # まだ進めない
    r = phone_inbox.import_items(db, arr)
    assert r.failed[0].get("gave_up") is True
    assert crud.get_setting(db, "phone_last_ts") == 3001       # 諦めたので先へ進む
    assert crud.get_setting(db, "gcal_status")["phone_failed"][0]["gave_up"] is True


def test_items_without_content_do_not_block(db):
    r = phone_inbox.import_items(db, [{"ts": 10, "type": "money", "amount": 0}, _study(11), "壊れた", {"ts": "x"}])
    assert r.added == 1 and r.failed == []
    assert crud.get_setting(db, "phone_last_ts") == 11


def _asg(db, title, due="2026-11-20", progress=0):
    a = models.Assignment(title=title, due_date=due, progress=progress, note="", category="大学", focus=False,
                          enabled=True, created="2026-11-01 00:00:00")
    db.add(a)
    db.commit()
    return a


def test_asg_note_matching_prefers_exact_and_ignores_short_partial(db):
    long_ = _asg(db, "英語レポート", due="2026-11-10")
    exact = _asg(db, "英語", due="2026-11-30")
    assert phone_inbox.find_assignment(db, "英語") is exact           # 期限が近い部分一致より、同じ名前
    assert phone_inbox.find_assignment(db, "ｴｲｺﾞ") is None
    assert phone_inbox.find_assignment(db, "英語 レポート！") is long_   # 記号・空白・全角半角は無視
    db.delete(exact)
    db.commit()
    assert phone_inbox.find_assignment(db, "英語") is None             # 2文字の部分一致では書かない（以前は書いていた）
    assert phone_inbox.find_assignment(db, "英語レポ") is long_         # 4文字以上の部分一致は同じもの


def test_asg_note_creates_new_when_no_match(db):
    phone_inbox.import_items(db, [{"ts": 50, "type": "asg_note", "title": "数学", "note": "p.10まで", "progress": "30"}])
    a = db.execute(select(models.Assignment)).scalars().one()
    assert (a.title, a.progress) == ("数学", 30) and "p.10まで" in a.note


def test_event_range_is_expanded_and_capped(db):
    phone_inbox.import_items(db, [{"ts": 60, "type": "event", "title": "旅行", "date": "2026-11-01",
                                   "endDate": "2026-12-31", "start": "9:00"}])
    rows = db.execute(select(models.LifeEvent).order_by(models.LifeEvent.date)).scalars().all()
    assert len(rows) == phone_inbox.EVENT_MAX_DAYS
    assert rows[0].date == "2026-11-01" and rows[0].start == "09:00"


# ---------- Apps Script との通信 ----------
@pytest.fixture()
def gas(db, monkeypatch):
    crud.set_setting(db, "gas_url", "https://script.example.invalid/exec")
    crud.set_setting(db, "gas_token", "t")
    crud.set_setting(db, "gcal_enabled", True)
    db.commit()
    sent = []

    def fake(url, payload):
        sent.append(payload)
        return fake.reply(payload)
    fake.reply = lambda p: {"ok": True}
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    return fake, sent


def test_phone_sync_connection_failure_is_502(db, gas):
    fake, _ = gas

    def boom(p):
        raise http_json.HttpError("接続できません: TimeoutError")
    fake.reply = boom
    with pytest.raises(HTTPException) as e:
        gcal_sync.phone_sync_once(db)
    assert e.value.status_code == 502
    assert "TimeoutError" in crud.get_setting(db, "gcal_status")["phone_error"]


def test_phone_sync_passes_pc_hooks_explicitly(db, gas):
    fake, sent = gas
    fake.reply = lambda p: {"ok": True, "cmd": "pc_stop", "timer": {}, "inbox": [_study(70)]}
    stopped = []
    r = gcal_sync.phone_sync_once(db, pc_timer=lambda: {"running": True, "task": "SPI"},
                                  pc_stop=lambda: stopped.append(1))
    assert r["added"] == 1 and stopped == [1]
    assert sent[0]["pc_timer"] == {"running": True, "task": "SPI"}
    assert not hasattr(gcal_sync, "pc_timer_provider") and not hasattr(gcal_sync, "pc_stop_handler")


def test_push_records_created_count(db, gas):
    fake, sent = gas
    fake.reply = lambda p: {"ok": True, "created": 3, "failed": 1}
    r = gcal_sync.push_calendar(db)
    assert (r["pushed"], r["failed"]) == (3, 1)
    st = crud.get_setting(db, "gcal_status")
    assert st["pushed"] == 3 and st["push_failed"] == 1 and "1件" in st["error"]
    fake.reply = lambda p: {"ok": True, "created": len(p["events"])}   # 古い Apps Script（failed なし）
    r = gcal_sync.push_calendar(db)
    assert r["failed"] == 0 and crud.get_setting(db, "gcal_status")["error"] is None


def test_phone_study_is_clamped_and_does_not_complete_habit(db, monkeypatch):
    """スマホの勉強の記録も1件8時間まで（sessions.record_session）。習慣の自動完了はしない"""
    from app import sessions
    called = []
    monkeypatch.setattr(quota, "auto_complete_habit_by_study", lambda *a, **k: called.append(a) or "full")
    phone_inbox.import_items(db, [_study(time.time() - 60, minutes=100000)])
    rows = _logs(db)
    assert sum(m for _, m in rows) == sessions.MAX_LOG_MINUTES
    assert called == []
