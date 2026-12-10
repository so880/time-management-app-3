"""Notion の取り込みと書き戻しが同時に動いたときのテスト（I-H3）。通信はすべて差し替え。

- 取り込みが Notion を読んでいる間に、アプリで完了 → 書き戻しが終わっても、取り込みで完了を 0% に戻さない
- 別のセッションが書き戻し待ちに足したものを、取り込み・書き戻しが上書きで消さない
- 取り込みの件数が上限を超えたら失敗として扱い、「Notion で消えた」にしない
"""
import threading
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app import crud, models, notion_client, notion_sync, notion_writeback
from app.services import assignments
from tests.test_notion import PID, TASK_SCHEMA, task, with_schema

SCHEMAS = {PID[8]: ("やること", TASK_SCHEMA)}


@pytest.fixture(autouse=True)
def _setup(monkeypatch, frozen_now):
    frozen_now(datetime(2026, 11, 10, 12, 0))
    monkeypatch.setattr(notion_writeback, "AUTO_KICK", False)

    def fail(*a, **k):
        raise AssertionError("本物の Notion に繋ごうとしました")
    monkeypatch.setattr(notion_client, "_request", fail)


@pytest.fixture()
def db(empty_db):
    crud.set_setting(empty_db, notion_client.TOKEN_KEY, "secret_test")
    crud.set_setting(empty_db, notion_sync.TASKS_DS_KEY, PID[8])
    empty_db.commit()
    notion_sync.apply_tasks(empty_db, [task(PID[0], "レポート"), task(PID[1], "ES")])
    empty_db.commit()
    return empty_db


def _other(db):
    """同じ DB の別のセッション（画面の操作・裏の書き戻しの代わり）"""
    return sessionmaker(bind=db.get_bind(), autoflush=False)()


def _asg(s, pid):
    return s.query(models.Assignment).filter_by(external_id=pid).one()


def _queue_pids(s):
    s.expire_all()
    return [q["page_id"] for q in (crud.get_setting(s, notion_writeback.WRITEBACK_KEY) or {}).get("queue", [])]


def test_writeback_during_query_does_not_revert(db, monkeypatch):
    """Notion を読んだ後（未完了の状態）に、アプリで完了して書き戻しまで終わった → 取り込みは 0% に戻さない"""
    sent = []

    def notion(method, path, token, body=None):
        if method == "PATCH":
            sent.append(path)
            return {}
        # 読んだ時点の Notion：まだ未完了。読み終えた直後に別のセッションで完了＋書き戻し
        pages = {"results": [task(PID[0], "レポート"), task(PID[1], "ES")], "has_more": False}
        other = _other(db)
        assignments.set_progress(other, _asg(other, PID[0]), 100)
        other.commit()
        notion_writeback.flush_writeback(other.get_bind(), force=True)
        other.close()
        return pages
    monkeypatch.setattr(notion_client, "_request", with_schema(notion, SCHEMAS))
    notion_sync.sync_once(db)
    db.expire_all()
    assert sent == [f"/pages/{PID[0]}"]
    assert _asg(db, PID[0]).progress == 100          # 以前は 0 に戻っていた
    assert _queue_pids(db) == []


def test_completion_added_by_other_session_is_kept(db):
    """取り込みのセッションが前に読んだ書き戻し待ちで上書きしない（別のセッションが足した待ちを消さない）"""
    notion_writeback.read_queue(db)                            # 取り込み側が先に読んでおく（古い値をセッションに持つ）
    other = _other(db)
    assignments.set_progress(other, _asg(other, PID[1]), 100)                # 別のセッションで完了 → 待ちに入る
    other.commit()
    other.close()
    notion_sync.apply_tasks(db, [task(PID[0], "レポート"), task(PID[1], "ES")], written_since=None)
    db.commit()
    assert _asg(db, PID[1]).progress == 100
    assert _queue_pids(db) == [PID[1]]


def test_flush_keeps_items_queued_while_sending(db, monkeypatch):
    """書き戻しで送っている間に足された待ちを、書き戻しの保存で消さない"""
    assignments.set_progress(db, _asg(db, PID[0]), 100)
    db.commit()

    def slow_send(method, path, token, body=None):
        other = _other(db)
        assignments.set_progress(other, _asg(other, PID[1]), 100)            # 送っている間に別の完了
        other.commit()
        other.close()
        return {}
    monkeypatch.setattr(notion_client, "_request", slow_send)
    r = notion_writeback.flush_writeback(db.get_bind(), force=True)
    assert r["sent"] == 1
    assert _queue_pids(db) == [PID[1]]


def test_sync_and_writeback_threads(db, monkeypatch):
    """スレッドで同時に動かしても、完了は戻らず、待ちも失われない"""
    read_done = threading.Event()
    go_on = threading.Event()
    errors = []

    def notion(method, path, token, body=None):
        if method == "PATCH":
            return {}
        pages = {"results": [task(PID[0], "レポート"), task(PID[1], "ES")], "has_more": False}
        read_done.set()
        go_on.wait(5)
        return pages
    monkeypatch.setattr(notion_client, "_request", with_schema(notion, SCHEMAS))

    def run_sync():
        s = _other(db)
        try:
            notion_sync.sync_once(s)
        except Exception as e:   # noqa: BLE001 （テストで中身を確かめる）
            errors.append(e)
        finally:
            s.close()
    t = threading.Thread(target=run_sync)
    t.start()
    assert read_done.wait(5)
    other = _other(db)
    assignments.set_progress(other, _asg(other, PID[0]), 100)
    other.commit()
    notion_writeback.flush_writeback(other.get_bind(), force=True)                 # 取り込みが Notion を読み終えた後に書き戻し
    other.close()
    go_on.set()
    t.join(10)
    assert not t.is_alive() and errors == []
    db.expire_all()
    assert _asg(db, PID[0]).progress == 100


def test_query_truncated_at_cap_is_failure(db, monkeypatch):
    monkeypatch.setattr(notion_client, "QUERY_MAX_PAGES", 2)
    calls = []

    def endless(method, path, token, body=None):
        calls.append(body)
        return {"results": [task(PID[0], "レポート")], "has_more": True, "next_cursor": "c"}
    monkeypatch.setattr(notion_client, "_request", with_schema(endless, SCHEMAS))
    with pytest.raises(HTTPException) as e:
        notion_sync.sync_once(db)
    assert e.value.status_code == 502 and len(calls) == 2
    db.expire_all()
    assert _asg(db, PID[1]).enabled is True             # 途中までの結果で「消えた」扱いにしない
    assert notion_sync.missing_page_ids(db) == set()
    assert "多すぎます" in crud.get_setting(db, notion_sync.STATUS_KEY)["error"]
