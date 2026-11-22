"""Notion への完了の書き戻し（notion_writeback）と、1日1回の取り込み（notion_sync.daily_sync_if_due）のテスト。
本物の Notion には繋がない（notion_client._request を差し替える）。

- 書き戻し待ちに足すのは services.assignments.set_progress を通したときだけ（全セッションのフックは使わない）
- 送る先はページ ID だけで決まる（同じ名前の項目が2つあっても、完了にした方だけ）
- 足した操作が commit されたら裏で1回送る。flush_writeback は呼び出し側のトランザクションを commit しない
- 送れなかったら間隔をあけて送り直す（失敗のたびに倍）
- 自動の取り込みは1日1回
"""
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import clock, crud, models, notion_client, notion_sync, notion_writeback, todo_api
from app.services import assignments
from tests.test_notion import PID, task

NOON = datetime(2026, 11, 10, 12, 0)


@pytest.fixture(autouse=True)
def _setup(monkeypatch, frozen_now):
    frozen_now(NOON)
    monkeypatch.setattr(notion_writeback, "AUTO_KICK", False)

    def fail(*a, **k):
        raise AssertionError("本物の Notion に繋ごうとしました")
    monkeypatch.setattr(notion_client, "_request", fail)


@pytest.fixture()
def db(empty_db):
    crud.set_setting(empty_db, notion_client.TOKEN_KEY, "secret_test")
    crud.set_setting(empty_db, notion_sync.TASKS_DS_KEY, PID[8])
    empty_db.commit()
    return empty_db


def _asg(db, pid):
    return db.query(models.Assignment).filter_by(external_id=pid).one()


def _queue(db):
    db.expire_all()
    return [q["page_id"] for q in notion_writeback.read_queue(db)["queue"]]


def test_same_title_only_matching_page_is_written_back(db, monkeypatch):
    notion_sync.apply_tasks(db, [task(PID[0], "レポート"), task(PID[1], "レポート")])
    db.commit()
    assignments.set_progress(db, _asg(db, PID[1]), 100)
    db.commit()
    assert _queue(db) == [PID[1]]
    sent = []
    monkeypatch.setattr(notion_client, "_request", lambda m, p, t, b=None: sent.append(p) or {})
    assert notion_writeback.flush_writeback(db.get_bind(), force=True) == {"sent": 1, "left": 0}
    assert sent == [f"/pages/{PID[1]}"]
    assert _asg(db, PID[0]).progress == 0


def test_direct_progress_change_is_not_queued(db):
    """set_progress を通さない変更（Notion からの取り込みと同じ扱い）は書き戻さない＝全セッションのフックは無い"""
    notion_sync.apply_tasks(db, [task(PID[0], "レポート")])
    db.commit()
    _asg(db, PID[0]).progress = 100
    db.commit()
    assert _queue(db) == []


def test_kick_after_commit_only(db, monkeypatch):
    notion_sync.apply_tasks(db, [task(PID[0], "レポート"), task(PID[1], "ES")])
    db.commit()
    kicks = []
    monkeypatch.setattr(notion_writeback, "AUTO_KICK", True)
    monkeypatch.setattr(notion_writeback, "kick_writeback", lambda bind=None: kicks.append(bind))
    assignments.set_progress(db, _asg(db, PID[0]), 100)
    assignments.set_progress(db, _asg(db, PID[1]), 100)
    assert kicks == []          # commit の前は送らない
    db.commit()
    assert len(kicks) == 1      # 2件でも1回だけ
    db.commit()
    assert len(kicks) == 1      # 次の commit では動かない（そのトランザクションだけ）


def test_flush_does_not_commit_callers_transaction(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + (tmp_path / "w.db").as_posix(), connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session() as s:
        crud.set_setting(s, notion_client.TOKEN_KEY, "secret_test")
        notion_sync.apply_tasks(s, [task(PID[0], "レポート")])
        s.commit()
        assignments.set_progress(s, _asg(s, PID[0]), 100)
        s.commit()
    monkeypatch.setattr(notion_client, "_request", lambda *a, **k: {})
    with Session() as caller:
        caller.add(models.Assignment(title="未保存", due_date="", progress=0, note="", created="",
                                     category="その他", focus=False, enabled=True))   # まだ commit していない変更
        assert notion_writeback.flush_writeback(engine, force=True)["sent"] == 1
        caller.rollback()
    with Session() as s:
        assert s.query(models.Assignment).filter_by(title="未保存").count() == 0
    engine.dispose()


def test_retry_waits_longer_after_each_failure(db, monkeypatch, frozen_now):
    notion_sync.apply_tasks(db, [task(PID[0], "レポート")])
    db.commit()
    assignments.set_progress(db, _asg(db, PID[0]), 100)
    db.commit()

    def offline(*a, **k):
        raise notion_client.NotionError("Notion に接続できません")
    monkeypatch.setattr(notion_client, "_request", offline)
    assert notion_writeback.flush_writeback(db.get_bind())["sent"] == 0       # 1回目の失敗
    sent = []
    monkeypatch.setattr(notion_client, "_request", lambda m, p, t, b=None: sent.append(p) or {})
    frozen_now(NOON + timedelta(seconds=notion_writeback.RETRY_BASE_SEC - 10))
    assert notion_writeback.flush_writeback(db.get_bind()) == {"sent": 0, "left": 1}   # まだ待つ
    frozen_now(NOON + timedelta(seconds=notion_writeback.RETRY_BASE_SEC + 1))
    assert notion_writeback.flush_writeback(db.get_bind()) == {"sent": 1, "left": 0}
    assert sent == [f"/pages/{PID[0]}"]


def test_daily_sync_runs_once_per_day(db, monkeypatch, frozen_now):
    runs = []
    monkeypatch.setattr(notion_sync, "poll_once", lambda bind=None: runs.append(bind))
    assert notion_sync.daily_sync_if_due(db) is True
    assert notion_sync.daily_sync_if_due(db) is False
    todo_api.get_today(db)      # 今日の一覧を開いても、同じ日は取り込まない
    frozen_now(NOON + timedelta(days=1))
    todo_api.get_today(db)      # 次の日に初めて開いたとき
    for _ in range(50):
        if len(runs) >= 2:
            break
        time.sleep(0.02)
    assert len(runs) == 2
    assert crud.get_setting(db, notion_sync.DAY_KEY) == clock.today_str(NOON + timedelta(days=1))


def test_daily_sync_skips_when_not_configured(empty_db, monkeypatch):
    monkeypatch.setattr(notion_sync, "poll_once", lambda bind=None: pytest.fail("設定していないのに取り込んだ"))
    assert notion_sync.daily_sync_if_due(empty_db) is False
