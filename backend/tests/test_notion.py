"""Notion 連携（notion_sync.py。2026-11-08）のテスト。通信はすべて差し替え（本物の Notion には繋がない）。

- 「やること」→ ルーレット項目の対応（種類→タグ・優先度高→重点・完了・期限の日時）
- 「予定」の取り込み対象（Google の写し・空き・筋トレ・AI面接練習は除く）と、Google との重なりの除外
- Notion で消えた → 抽選から外す（行は残す）、似た名前の手入力の項目の確認（つなぐ／別のまま）
- 完了の書き戻し：送る内容はステータスだけ、送れなければ残して再試行、取り消しは書かない
- 抽選の重み（重点×期限）、制限（特例・解放判定・カメラ）が Notion を読まないこと、DB の版2への更新
"""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import crud, gcal_sync, logic, migrate, models, notion_client, notion_mapping, notion_sync, notion_writeback, settings_api, todo_api
from app.services import assignments
from app.life_assignments import (AssignmentBody, delete_assignment, list_assignments, roulette_pool_items,
                                  update_assignment)
from app.services import gate

TODAY = date(2026, 11, 10)   # 「今日」は固定する（conftest の frozen_now。日付の境目でテストの結果が変わらないように）
JST = timezone(timedelta(hours=9))
PID = ["11111111-1111-1111-1111-11111111111%d" % i for i in range(10)]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch, frozen_now):
    frozen_now(datetime.combine(TODAY, datetime.min.time()).replace(hour=12))
    monkeypatch.setattr(notion_writeback, "AUTO_KICK", False)      # 完了の直後に裏で送る処理は止める
    monkeypatch.setattr(notion_mapping, "LOCAL_TZ", JST)

    def fail(*a, **k):   # 差し替え忘れで本物に繋がないように
        raise AssertionError("本物の Notion に繋ごうとしました")
    monkeypatch.setattr(notion_client, "_request", fail)


@pytest.fixture()
def db(empty_db):
    s = empty_db   # conftest のインメモリ DB
    gate.ensure_gate_defaults(s)
    s.commit()
    return s


# ---------- Notion のページの形（API の返事と同じ形） ----------
def _title(v):
    return {"type": "title", "title": [{"plain_text": v}]}


def _rt(v):
    return {"type": "rich_text", "rich_text": [{"plain_text": v}] if v else []}


def _sel(v, typ="select"):
    return {"type": typ, typ: {"name": v} if v else None}


def _date(start, end=None):
    return {"type": "date", "date": {"start": start, "end": end, "time_zone": None} if start else None}


def task(pid, title, status="未着手", due=None, due_end=None, kind="大学", prio="中", hours=None, summary="",
         plan=None, edited="2026-11-08T00:00:00.000Z"):
    return {"object": "page", "id": pid, "in_trash": False, "last_edited_time": edited, "properties": {
        "タスク名": _title(title), "ステータス": _sel(status, "status"), "期限": _date(due, due_end),
        "作業予定": _date(*(plan or (None, None))), "優先度": _sel(prio), "種類": _sel(kind),
        "所要時間（h）": {"type": "number", "number": hours}, "要約": _rt(summary)}}


def ev(pid, name, start, end=None, kind="就活", category=None, done=False, memo=""):
    return {"object": "page", "id": pid, "in_trash": False, "properties": {
        "時刻": _title("13:00〜15:00"), "名前": _rt(name), "日時": _date(start, end), "種類": _sel(kind),
        "区分": _sel(category), "完了": {"type": "checkbox", "checkbox": done}, "メモ": _rt(memo),
        "内容": {"type": "formula", "formula": {"type": "string", "string": "x"}}}}


def _schema(**types):
    """データソースの列の定義（GET /data_sources/{id} の properties と同じ形）"""
    return {name: {"id": name, "name": name, "type": typ, typ: {}} for name, typ in types.items()}


TASK_SCHEMA = _schema(**{"タスク名": "title", "ステータス": "status", "期限": "date", "作業予定": "date",
                         "優先度": "select", "種類": "select", "所要時間（h）": "number", "要約": "rich_text"})
EVENT_SCHEMA = _schema(**{"時刻": "title", "名前": "rich_text", "日時": "date", "種類": "select",
                          "区分": "select", "完了": "checkbox", "メモ": "rich_text", "内容": "formula"})


def with_schema(fn, schemas):
    """_request の差し替えに、データソースの列の定義の返事（GET /data_sources/{id}）を足す。
    schemas＝{データソース ID: (名前, properties)}。それ以外の呼び出しは fn に渡す"""
    def request(method, path, token, body=None):
        if method == "GET" and path.startswith("/data_sources/"):
            ds = path.rsplit("/", 1)[1]
            if ds not in schemas:
                raise notion_client.NotionError("Notion 404: 見つかりません")
            name, props = schemas[ds]
            return {"object": "data_source", "id": ds, "title": [{"plain_text": name}], "properties": props}
        return fn(method, path, token, body)
    return request


def _asg(db, pid):
    return db.query(models.Assignment).filter_by(external_id=pid).one()


def _sync_tasks(db, pages):
    st = notion_sync.apply_tasks(db, pages)
    db.commit()
    return st


def _queue(db):
    return crud.get_all_settings(db).get(notion_writeback.WRITEBACK_KEY, {}).get("queue", [])


# ---------- 対応（マッピング） ----------
def test_task_mapping():
    t = notion_mapping.task_from_page(task(PID[0], "A社 ES", due="2026-11-20T15:00:00.000+00:00", kind="就活(ES・提出)",
                                        prio="高", hours=1.5, summary="400字"))
    assert (t["tag"], t["focus"], t["done"]) == ("就活", True, False)
    assert (t["due_date"], t["due_time"]) == ("2026-11-21", "00:00")   # UTC → 日本時間
    assert t["note"] == "400字\n所要時間 1.5時間"
    assert notion_mapping.task_from_page(task(PID[0], "x", kind="面接対策"))["tag"] == "就活"
    assert notion_mapping.task_from_page(task(PID[0], "x", kind="生活・手続き"))["tag"] == "私用"
    assert notion_mapping.task_from_page(task(PID[0], "x", kind="大学"))["tag"] == "大学"
    assert notion_mapping.task_from_page(task(PID[0], "x", kind=""))["tag"] == "その他"
    assert notion_mapping.task_from_page(task(PID[0], "x", kind="遊び"))["excluded"] is True
    # 日付だけの期限・期間の期限（終わりの日）
    assert notion_mapping.task_from_page(task(PID[0], "x", due="2026-11-20"))["due_date"] == "2026-11-20"
    t2 = notion_mapping.task_from_page(task(PID[0], "x", due="2026-11-20", due_end="2026-11-22", status="完了"))
    assert (t2["due_date"], t2["due_time"], t2["done"]) == ("2026-11-22", "", True)


def test_event_filtering():
    f = notion_mapping.event_from_page
    assert f(ev(PID[0], "面接", "2026-11-20T13:00:00+09:00", "2026-11-20T14:00:00+09:00"))["title"] == "面接"
    assert f(ev(PID[0], "写し", "2026-11-20T13:00:00+09:00", category="動かせない(Google)")) is None
    for k in notion_mapping.EXCLUDED_EVENT_KINDS:
        assert f(ev(PID[0], "x", "2026-11-20T13:00:00+09:00", kind=k)) is None
    assert set(notion_mapping.EXCLUDED_EVENT_KINDS) == {"空き", "筋トレ", "AI面接練習"}
    assert f(ev(PID[0], "日時なし", None)) is None


def test_import_update_and_done(db):
    d = (TODAY + timedelta(days=5)).isoformat()
    st = _sync_tasks(db, [task(PID[0], "レポート", due=d, prio="高"), task(PID[1], "遊ぶ", kind="遊び")])
    assert st["added"] == 1
    a = _asg(db, PID[0])
    assert (a.title, a.source, a.category, a.focus, a.due_date, a.enabled, a.progress) == \
        ("レポート", "notion", "大学", True, d, True, 0)
    assert db.query(models.Assignment).count() == 1            # 遊びは取り込まない
    _sync_tasks(db, [task(PID[0], "レポート（改）", due=d, status="完了")])
    a = _asg(db, PID[0])
    assert (a.title, a.progress) == ("レポート（改）", 100)
    assert _queue(db) == []                                       # 取り込みでの完了は書き戻さない
    _sync_tasks(db, [task(PID[0], "レポート（改）", due=d, status="進行中")])
    assert _asg(db, PID[0]).progress == 0                        # Notion で未完了に戻した


def test_deleted_in_notion_is_disabled_and_kept(db):
    _sync_tasks(db, [task(PID[0], "A"), task(PID[1], "B")])
    b = _asg(db, PID[1])
    db.add(models.TodoItem(kind="must", title="B", date=TODAY.isoformat(), enabled=True, created="", asg_id=b.id))
    db.commit()
    st = _sync_tasks(db, [task(PID[0], "A")])
    assert st["removed"] == 1
    b = _asg(db, PID[1])
    assert b.enabled is False and b.title == "B"                 # 行は残す（今日の必須から参照されている）
    assert "B" not in [t for t, *_ in roulette_pool_items(db)]
    # Notion の取り込みは止めた（2026-12-03 依頼者の決定 6）ので、Notion にまだある項目もアプリで消せる（点検 7）
    assert delete_assignment(_asg(db, PID[0]).id, db) == {"ok": True}
    assert db.query(models.Assignment).filter_by(external_id=PID[0]).count() == 0
    _sync_tasks(db, [task(PID[0], "A"), task(PID[1], "B")])     # ごみ箱から戻した
    assert _asg(db, PID[1]).enabled is True
    _sync_tasks(db, [task(PID[0], "A"), task(PID[1], "B", kind="遊び")])   # 種類を遊びにした＝抽選から外す
    assert _asg(db, PID[1]).enabled is False


def test_similar_manual_item_waits_for_answer_then_links(db):
    manual = models.Assignment(title="A社 ES提出", due_date="", progress=0, note="", created="",
                               category="就活", focus=False, enabled=True)
    other = models.Assignment(title="TOEIC 単語", due_date="", progress=0, note="", created="",
                              category="その他", focus=False, enabled=True)
    db.add_all([manual, other])
    db.commit()
    pages = [task(PID[0], "A社ES提出", kind="就活(ES・提出)"), task(PID[1], "B社 面接対策", kind="面接対策"),
             task(PID[2], "TOEIC単語帳 Part5", kind="大学")]
    st = _sync_tasks(db, pages)
    cands = crud.get_all_settings(db)[notion_sync.CANDIDATES_KEY]
    assert {c["page_id"] for c in cands} == {PID[0], PID[2]}   # 似ている2件は確認待ち（取り込まない）
    assert st["waiting"] == 2 and st["added"] == 1
    # 同じものとしてつなぐ／別のまま
    notion_sync.notion_link(notion_sync.LinkBody(page_id=PID[0], asg_id=manual.id), db)
    notion_sync.notion_link(notion_sync.LinkBody(page_id=PID[2], asg_id=None), db)
    with pytest.raises(HTTPException):
        notion_sync.notion_link(notion_sync.LinkBody(page_id=PID[1], asg_id=manual.id), db)
    st = _sync_tasks(db, pages)
    assert st["linked"] == 1 and st["added"] == 1
    m = db.get(models.Assignment, manual.id)
    assert (m.external_id, m.source, m.title) == (PID[0], "notion", "A社ES提出")
    assert db.get(models.Assignment, other.id).external_id is None
    assert crud.get_all_settings(db)[notion_sync.CANDIDATES_KEY] == []
    assert db.query(models.Assignment).count() == 4


def test_similar():
    assert notion_sync.similar("A社 ES提出", "a社es提出")
    assert notion_sync.similar("時間管理アプリ　コード", "時間管理アプリのコード")
    assert not notion_sync.similar("ES", "ESの添削を頼む（B社）")   # 短すぎる部分一致は数えない
    assert not notion_sync.similar("英語", "数学")


# ---------- 完了の書き戻し ----------
def test_writeback_payload_is_status_only():
    assert notion_writeback.writeback_payload() == {"properties": {"ステータス": {"status": {"name": "完了"}}}}


def test_completion_in_app_is_queued_and_sent(db, monkeypatch):
    _sync_tasks(db, [task(PID[0], "レポート"), task(PID[1], "ES")])
    a = _asg(db, PID[0])
    # 名前・期限・タグを送っても変わらない。進捗だけ変わる
    update_assignment(a.id, AssignmentBody(title="別名", due_date="2030-01-01", progress=100, category="私用",
                                           focus=True, note="x", enabled=True), db)
    a = _asg(db, PID[0])
    assert (a.title, a.due_date, a.category, a.focus, a.note, a.progress) == ("レポート", "", "大学", False, "", 100)
    assert [q["page_id"] for q in _queue(db)] == [PID[0]]
    # 必須のチェック（ルーレット項目から格上げした必須）でも同じ
    b = _asg(db, PID[1])
    db.add(models.TodoItem(kind="must", title="ES", date=TODAY.isoformat(), enabled=True, created="", asg_id=b.id))
    db.commit()
    must = db.query(models.TodoItem).filter_by(kind="must").one()
    todo_api.check_item(todo_api.CheckBody(item_id=must.id, done=True), db)
    assert [q["page_id"] for q in _queue(db)] == [PID[0], PID[1]]
    # 送る（PATCH /v1/pages/{id} にステータスだけ）
    crud.set_setting(db, notion_client.TOKEN_KEY, "secret_test")
    db.commit()
    sent = []
    monkeypatch.setattr(notion_client, "_request", lambda m, p, t, b=None: sent.append((m, p, t, b)) or {})
    r = notion_writeback.flush_writeback(db.get_bind(), force=True)
    assert r == {"sent": 2, "left": 0}
    assert sent == [("PATCH", f"/pages/{PID[0]}", "secret_test", notion_writeback.writeback_payload()),
                    ("PATCH", f"/pages/{PID[1]}", "secret_test", notion_writeback.writeback_payload())]
    log = crud.get_all_settings(db)[notion_writeback.WRITEBACK_KEY]["log"]
    assert [x["ok"] for x in log] == [True, True]


def test_writeback_retry_and_uncomplete(db, monkeypatch):
    _sync_tasks(db, [task(PID[0], "レポート"), task(PID[1], "ES")])
    crud.set_setting(db, notion_client.TOKEN_KEY, "secret_test")
    for pid in PID[:2]:
        assignments.set_progress(db, _asg(db, pid), 100)
    db.commit()
    assert len(_queue(db)) == 2

    def offline(*a, **k):
        raise notion_client.NotionError("Notion に接続できません: URLError")
    monkeypatch.setattr(notion_client, "_request", offline)
    assert notion_writeback.flush_writeback(db.get_bind(), force=True) == {"sent": 0, "left": 2}
    assert [q["tries"] for q in _queue(db)] == [1, 1]
    # 次の取り込みで Notion がまだ未完了でも、書き戻し待ちのものはアプリの完了を消さない
    _sync_tasks(db, [task(PID[0], "レポート"), task(PID[1], "ES")])
    assert _asg(db, PID[0]).progress == 100
    # アプリで完了を取り消した → Notion には書かず、待ちからも外す
    assignments.set_progress(db, _asg(db, PID[1]), 0)
    db.commit()
    assert [q["page_id"] for q in _queue(db)] == [PID[0]]
    sent = []
    monkeypatch.setattr(notion_client, "_request", lambda m, p, t, b=None: sent.append(p) or {})
    assert notion_writeback.flush_writeback(db.get_bind(), force=True) == {"sent": 1, "left": 0}
    assert sent == [f"/pages/{PID[0]}"]
    # Notion 側が完了になった
    _sync_tasks(db, [task(PID[0], "レポート", status="完了"), task(PID[1], "ES")])
    assert _asg(db, PID[0]).progress == 100 and _queue(db) == []


def test_manual_items_are_never_written_back(db):
    db.add(models.Assignment(title="手入力", due_date="", progress=0, note="", created="", category="その他",
                             focus=False, enabled=True))
    db.commit()
    a = db.query(models.Assignment).one()
    assignments.set_progress(db, a, 100)
    db.commit()
    assert _queue(db) == []


def test_bad_page_id_is_rejected():
    with pytest.raises(notion_client.NotionError):
        notion_writeback.send_done("t", "../databases/x")


# ---------- 取り込み全体（失敗しても前のデータを残す） ----------
def test_sync_once_keeps_previous_data_on_failure(db, monkeypatch):
    crud.set_setting(db, notion_client.TOKEN_KEY, "secret_test")
    crud.set_setting(db, notion_sync.TASKS_DS_KEY, PID[8])
    crud.set_setting(db, notion_sync.EVENTS_DS_KEY, PID[9])
    db.commit()
    d = TODAY.isoformat()

    def ok(method, path, token, body=None):
        assert token == "secret_test" and method == "POST"
        if path == f"/data_sources/{PID[8]}/query":
            return {"results": [task(PID[0], "レポート")], "has_more": False}
        if path == f"/data_sources/{PID[9]}/query":
            return {"results": [ev(PID[1], "説明会", f"{d}T13:00:00+09:00", f"{d}T14:00:00+09:00"),
                                ev(PID[2], "空き", f"{d}T15:00:00+09:00", f"{d}T16:00:00+09:00", kind="空き")],
                    "has_more": False}
        raise AssertionError(path)
    monkeypatch.setattr(notion_client, "_request",
                        with_schema(ok, {PID[8]: ("やること", TASK_SCHEMA), PID[9]: ("予定", EVENT_SCHEMA)}))
    r = notion_sync.sync_once(db)
    assert (r["tasks"], r["events"]) == (1, 1)
    st = crud.get_all_settings(db)[notion_sync.STATUS_KEY]
    assert st["last_success"] and st["error"] is None

    def down(*a, **k):
        raise notion_client.NotionError("Notion 401: トークンが正しくありません")
    monkeypatch.setattr(notion_client, "_request", down)
    with pytest.raises(HTTPException):
        notion_sync.sync_once(db)
    st = crud.get_all_settings(db)[notion_sync.STATUS_KEY]
    assert "401" in st["error"] and st["last_success"]
    assert db.query(models.NotionEvent).count() == 1 and _asg(db, PID[0]).title == "レポート"


# ---------- 選んだデータベースの形の確認（2026-11-09：「予定」を「やること」にも選んで名前なしの項目が入った事故） ----------
SCHEMAS = {PID[8]: ("やること", TASK_SCHEMA), PID[9]: ("予定", EVENT_SCHEMA)}


def _no_query(method, path, token, body=None):
    raise AssertionError(f"形の確認の後に読もうとしました: {method} {path}")


def test_schema_fits():
    assert notion_mapping.fits(TASK_SCHEMA) == "tasks"
    assert notion_mapping.fits(EVENT_SCHEMA) == "events"
    assert notion_mapping.fits({}) is None
    wrong_type = dict(TASK_SCHEMA, 期限=_schema(期限="rich_text")["期限"])
    assert notion_mapping.fits(wrong_type) is None
    assert notion_mapping.schema_problems(wrong_type, "tasks") == ["期限（日付）"]
    assert notion_mapping.schema_problems(EVENT_SCHEMA, "tasks") == ["タスク名（タイトル）", "ステータス（ステータス）",
                                                                     "期限（日付）"]


def test_config_rejects_mismatched_schema(db, monkeypatch):
    crud.set_setting(db, notion_client.TOKEN_KEY, "secret_test")
    db.commit()
    monkeypatch.setattr(notion_client, "_request", with_schema(_no_query, SCHEMAS))
    # 「予定」のデータベースを「やること」に選ぶ → 422（足りない列の名前つき）、何も保存しない
    with pytest.raises(HTTPException) as e:
        notion_sync.notion_config(notion_sync.ConfigBody(tasks_ds=PID[9], events_ds=PID[9]), db)
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        notion_sync.notion_config(notion_sync.ConfigBody(tasks_ds=PID[9]), db)
    assert e.value.status_code == 422 and "タスク名（タイトル）" in e.value.detail and "期限（日付）" in e.value.detail
    with pytest.raises(HTTPException) as e:
        notion_sync.notion_config(notion_sync.ConfigBody(events_ds=PID[8]), db)
    assert e.value.status_code == 422 and "名前（テキスト）" in e.value.detail
    s = crud.get_all_settings(db)
    assert not s.get(notion_sync.TASKS_DS_KEY) and not s.get(notion_sync.EVENTS_DS_KEY)
    # 合っていれば保存する
    r = notion_sync.notion_config(notion_sync.ConfigBody(tasks_ds=PID[8], events_ds=PID[9]), db)
    assert (r["tasks_ds"], r["events_ds"]) == (PID[8], PID[9])


def test_config_rejects_same_id_for_both(db, monkeypatch):
    crud.set_setting(db, notion_client.TOKEN_KEY, "secret_test")
    crud.set_setting(db, notion_sync.EVENTS_DS_KEY, PID[8])     # 前に保存した値と同じものを選ぶのも拒む
    db.commit()
    monkeypatch.setattr(notion_client, "_request", with_schema(_no_query, SCHEMAS))
    with pytest.raises(HTTPException) as e:
        notion_sync.notion_config(notion_sync.ConfigBody(tasks_ds=PID[8]), db)
    assert e.value.status_code == 422 and "同じ" in e.value.detail
    assert not crud.get_all_settings(db).get(notion_sync.TASKS_DS_KEY)


def test_untitled_pages_are_skipped(db):
    st = _sync_tasks(db, [task(PID[0], ""), task(PID[1], "レポート"), task(PID[2], "", plan=("2026-11-10", None))])
    assert st["added"] == 1 and st["untitled"] == 2
    assert db.query(models.Assignment).count() == 1 and _asg(db, PID[1]).title == "レポート"
    assert notion_sync.apply_events(db, [], [task(PID[2], "", plan=("2026-11-10", None))]) == 0


def test_sync_with_wrong_schema_imports_nothing(db, monkeypatch):
    """事故の再現：「やること」と「予定」の両方に「予定」のデータベース → 何も取り込まず、理由を残す"""
    crud.set_setting(db, notion_client.TOKEN_KEY, "secret_test")
    crud.set_setting(db, notion_sync.TASKS_DS_KEY, PID[9])
    crud.set_setting(db, notion_sync.EVENTS_DS_KEY, PID[9])
    db.commit()
    monkeypatch.setattr(notion_client, "_request", with_schema(_no_query, SCHEMAS))
    with pytest.raises(HTTPException) as e:
        notion_sync.sync_once(db)
    assert e.value.status_code == 422
    assert "同じ" in crud.get_setting(db, notion_sync.STATUS_KEY)["error"]
    # 別々でも形が合わなければ取り込まない（「やること」に「予定」）
    crud.set_setting(db, notion_sync.EVENTS_DS_KEY, "")
    db.commit()
    with pytest.raises(HTTPException) as e:
        notion_sync.sync_once(db)
    assert e.value.status_code == 422
    st = crud.get_setting(db, notion_sync.STATUS_KEY)
    assert "タスク名（タイトル）" in st["error"] and not st.get("last_success")
    assert db.query(models.Assignment).count() == 0 and db.query(models.NotionEvent).count() == 0


def test_databases_list_marks_fitting_slot(db, monkeypatch):
    crud.set_setting(db, notion_client.TOKEN_KEY, "secret_test")
    db.commit()
    other = PID[7]

    def search(method, path, token, body=None):
        assert (method, path) == ("POST", "/search")
        return {"results": [
            # 検索の結果に列の定義があるもの・無いもの（1つずつ読む）の両方
            {"object": "data_source", "id": PID[9], "title": [{"plain_text": "予定"}], "properties": EVENT_SCHEMA},
            {"object": "data_source", "id": PID[8], "title": [{"plain_text": "作業"}]},
            {"object": "data_source", "id": other, "title": [{"plain_text": "やること（古い）"}],
             "properties": _schema(名前="title")},
        ], "has_more": False}
    monkeypatch.setattr(notion_client, "_request", with_schema(search, SCHEMAS))
    r = notion_sync.notion_databases(db)
    fits = {d["id"]: d["fits"] for d in r["databases"]}
    assert fits == {PID[9]: "events", PID[8]: "tasks", other: None}
    assert "properties" not in json.dumps(r)
    assert r["guess"] == {"tasks_ds": PID[8], "events_ds": PID[9]}   # 名前ではなく形で選ぶ

    def search_no_tasks(method, path, token, body=None):
        return {"results": [
            {"object": "data_source", "id": PID[9], "title": [{"plain_text": "予定"}], "properties": EVENT_SCHEMA},
            {"object": "data_source", "id": PID[6], "title": [{"plain_text": "予定のコピー"}], "properties": EVENT_SCHEMA},
        ], "has_more": False}
    monkeypatch.setattr(notion_client, "_request", with_schema(search_no_tasks, SCHEMAS))
    r = notion_sync.notion_databases(db)
    assert r["guess"] == {"tasks_ds": "", "events_ds": ""}   # 合うものが1つでない → 最初から選ばない


def test_events_dedup_against_google_and_work_plan(db):
    d = TODAY.isoformat()
    n = notion_sync.apply_events(db, [
        ev(PID[1], "A社 面接", f"{d}T13:00:00+09:00", f"{d}T14:00:00+09:00", kind="面接・面談"),
        ev(PID[2], "夕食・風呂", f"{d}T18:00:00+09:00", f"{d}T19:00:00+09:00", kind="ルーティン"),
        ev(PID[3], "夜行バス", f"{d}T23:00:00+09:00",
           f"{(TODAY + timedelta(days=1)).isoformat()}T06:00:00+09:00", kind="生活"),
    ], [task(PID[0], "レポート", plan=(f"{d}T10:00:00+09:00", f"{d}T11:30:00+09:00")),
        task(PID[4], "終わった", status="完了", plan=(f"{d}T09:00:00+09:00", None))])
    db.commit()
    assert n == 4
    google = {d: [{"title": "A社　面接", "allday": False, "start": "13:30", "end": "14:30"}]}
    day = notion_sync.notion_events_between(db, d, d, google)[d]
    assert [(e["title"], e["origin"], e["start"], e["end"]) for e in day] == [
        ("レポート", "work", "10:00", "11:30"), ("夕食・風呂", "event", "18:00", "19:00"),
        ("夜行バス", "event", "23:00", "24:00")]
    nxt = (TODAY + timedelta(days=1)).isoformat()
    assert [(e["start"], e["end"]) for e in notion_sync.notion_events_for(db, nxt)] == [("00:00", "06:00")]
    # 1日分のまとめ（今日タブ）には出さない（Notion の取り込みを止めた：2026-12-03 依頼者の決定 6。代わりにシートの予定）
    from app import life_calendar
    assert "notion" not in life_calendar.get_day(d, db)


def test_day_setup_work_today_rows(db):
    """Notion の作業予定に今日が入るやること（work_today_rows。読むだけ）。
    起動画面には出さない（Notion の取り込みを止めた：2026-12-03 依頼者の決定 6。day_setup_state の work_today は空）"""
    d = TODAY.isoformat()
    far = (TODAY + timedelta(days=10)).isoformat()
    tasks = [
        task(PID[0], "AI面接", due=far, plan=(f"{(TODAY - timedelta(days=1)).isoformat()}", f"{TODAY + timedelta(days=1)}")),
        task(PID[1], "ES", due=d, plan=(f"{d}T10:00:00+09:00", f"{d}T11:00:00+09:00")),
        task(PID[2], "来週の分", plan=(f"{TODAY + timedelta(days=7)}", None)),
        task(PID[3], "期限なし", plan=(d, None)),
    ]
    _sync_tasks(db, tasks)
    notion_sync.apply_events(db, [], tasks)
    db.commit()
    st = todo_api.day_setup_state(db)
    assert st["work_today"] == []
    work = {w["title"]: w for w in todo_api.work_today_rows(db, d)}
    assert set(work) == {"AI面接", "ES", "期限なし"}            # 来週の作業予定は出さない
    assert work["AI面接"]["allday"] is True and work["AI面接"]["forced"] is False
    assert (work["ES"]["start"], work["ES"]["end"], work["ES"]["forced"]) == ("10:00", "11:00", True)
    assert work["期限なし"]["due"] == ""
    # 繰り越し行の Notion の項目には印が付く
    assert all(r["notion"] for r in st["rows"] if r["source"] == "asg")
    # 選んだもの（期限なし・期限が先）を必須に入れる。名前・期限は Notion のまま
    rows = [todo_api.SetupRow(title=w["title"], asg_id=w["asg_id"], due=w["due"], must=True)
            for w in (work["AI面接"], work["期限なし"])]
    out = todo_api.confirm_day_setup(todo_api.DaySetupBody(rows=rows), db)
    assert out["result"]["must"] == 2
    assert sorted(r["title"] for r in out["rows"] if r["source"] == "today") == ["AI面接", "期限なし"]
    assert _asg(db, PID[3]).due_date == ""
    # 完了した項目は出さない
    _asg(db, PID[0]).progress = 100
    db.commit()
    assert "AI面接" not in {w["title"] for w in todo_api.work_today_rows(db, d)}


# ---------- 抽選の重み ----------
def test_deadline_weight_formula():
    w = logic.deadline_weight
    assert [w(None), w(-3), w(0), w(1), w(2), w(6), w(7), w(30)] == [1, 3, 3, 3, 2, 2, 1, 1]
    assert logic.item_weight(True, 0) == 9 and logic.item_weight(True, None) == 3 and logic.item_weight(False, 4) == 2
    pool = logic.get_pool(mock_exam_done=True, items=[("A", False, None), ("B", True, 0), ("C", False, -2)])
    # 2段階（2026-11-08）：締め切りの段階（期限切れ〜7日後）があれば期限なしの A は出ない。段階の中は従来の重み
    assert (pool.count("A"), pool.count("B"), pool.count("C")) == (0, 9, 3)
    assert logic.get_pool(mock_exam_done=True, items=[("X", True)]).count("X") == 3   # 従来の形も使える


def test_pool_keeps_overdue_and_marks_it(db):
    past = (TODAY - timedelta(days=2)).isoformat()
    _sync_tasks(db, [task(PID[0], "遅れたES", due=past)])
    assert ("遅れたES", False, -2) in roulette_pool_items(db)
    d = list_assignments(db)
    row = next(x for x in d if x["title"] == "遅れたES")
    assert row["overdue"] is True and row["notion"] is True


# ---------- 制限から切り離されていること ----------
def test_notion_never_feeds_exemptions_or_gate(db, monkeypatch):
    d = TODAY.isoformat()
    # 面接らしい Notion の予定・完了済みの Notion の項目を入れても、特例・解放は変わらない
    notion_sync.apply_events(db, [ev(PID[1], "A社 最終面接", f"{d}T00:00:00+09:00", f"{d}T23:59:00+09:00",
                                     kind="面接・面談")], [])
    _sync_tasks(db, [task(PID[0], "今日の必須と同じ名前", status="完了")])
    db.add(models.TodoItem(kind="must", title="今日の必須と同じ名前", date=d, enabled=True, created=""))
    crud.set_setting(db, todo_api.DAY_SETUP_KEY, d)
    db.commit()
    assert gate.exemption_windows(db, d) == []
    assert gate.current_exemption(db) is None
    g = gate.gate_state(db)
    assert g["tasks_done"] is False and g["exempt"] is None
    from app import presence_api
    assert all(w["source"] != "event" for w in presence_api.camera_off_windows(db, d))
    assert presence_api.class_blocks(db, d) == []


def test_restriction_code_does_not_read_notion():
    root = Path(__file__).resolve().parents[2]
    for f in ("backend/app/gate_api.py", "backend/app/policy.py", "backend/app/exemption_api.py",
              "backend/app/presence_api.py", "backend/app/logic.py", "desktop/blocker.py", "desktop/site_blocker.py",
              "desktop/stop_guard.py", "desktop/lock_notice.py", "desktop/appctl.py"):
        text = (root / f).read_text(encoding="utf-8").lower()
        assert "notion" not in text, f


def test_notion_deadlines_not_sent_to_google(db):
    d = (TODAY + timedelta(days=2)).isoformat()
    _sync_tasks(db, [task(PID[0], "Notionの締切", due=d)])
    db.add(models.Assignment(title="手入力の締切", due_date=d, progress=0, note="", created="", category="大学",
                             focus=False, enabled=True))
    db.commit()
    events, _s, _e = gcal_sync.build_events(db)
    text = json.dumps(events, ensure_ascii=False)
    assert "手入力の締切" in text and "Notionの締切" not in text


def test_token_is_never_returned_to_screen(db):
    crud.set_setting(db, notion_client.TOKEN_KEY, "ntn_secret_value")
    db.commit()
    out = settings_api._settings_for_screen(crud.get_all_settings(db))
    assert out[notion_client.TOKEN_KEY] == "" and out["secrets_set"][notion_client.TOKEN_KEY] is True
    assert "ntn_secret_value" not in json.dumps(notion_sync.notion_status(db))


# ---------- DB の版2への更新（構造の複製で確認。本物の DB は使わない） ----------
def _v1_db(path):
    """版1の形（assignments に Notion の列がない・notion_events がない）"""
    eng = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(eng)
    eng.dispose()
    con = sqlite3.connect(path)
    con.executescript("""
    DROP TABLE notion_events;
    DROP INDEX ix_assignments_external_id;
    ALTER TABLE assignments DROP COLUMN source;
    ALTER TABLE assignments DROP COLUMN external_id;
    ALTER TABLE assignments DROP COLUMN external_edited;
    ALTER TABLE assignments DROP COLUMN due_time;
    INSERT INTO settings VALUES ('block_enabled', 'true');
    INSERT INTO assignments (id, title, due_date, progress, note, created, category, focus, enabled)
        VALUES (1, '手入力の項目', '2026-11-20', 30, 'メモ', '', '大学', 1, 1),
               (2, '終わった項目', '', 100, '', '', 'その他', 0, 1);
    PRAGMA user_version = 1;
    """)
    con.commit()
    con.close()


def test_upgrade_v2_keeps_existing_rows(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "v1.db"
    _v1_db(path)
    engine = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(engine)   # 起動時と同じ順（notion_events はここで作られる）
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION
    assert list((tmp_path / "backups").glob(f"before_schema_v{migrate.SCHEMA_VERSION}_*.db"))
    con = sqlite3.connect(path)
    rows = con.execute("SELECT id, title, progress, source, external_id, external_edited, due_time "
                       "FROM assignments ORDER BY id").fetchall()
    assert rows == [(1, "手入力の項目", 30, "manual", None, "", ""), (2, "終わった項目", 100, "manual", None, "", "")]
    idx = con.execute("SELECT sql FROM sqlite_master WHERE name = 'ix_assignments_external_id'").fetchone()[0]
    assert "UNIQUE" in idx and "external_id IS NOT NULL" in idx
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()
    # 既存の行の動き（抽選・期限）は変わらない
    s = sessionmaker(bind=engine)()
    left = (date(2026, 11, 20) - TODAY).days
    assert roulette_pool_items(s) == [("手入力の項目", True, left)]
    # 同じページ ID は1行だけ
    s.add(models.Assignment(title="n1", source="notion", external_id=PID[0], created=""))
    s.commit()
    s.add(models.Assignment(title="n2", source="notion", external_id=PID[0], created=""))
    with pytest.raises(Exception):
        s.commit()
    s.rollback()
    s.close()
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION


def test_upgrade_from_v0_includes_v2(tmp_path, monkeypatch):
    """版0（2026-11-06 より前）から一気に上げても新しい列が既定値で入る"""
    from app import config
    from tests.test_migrate import _old_db
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "old.db"
    _old_db(path)
    engine = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(engine)
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION
    con = sqlite3.connect(path)
    assert con.execute("SELECT source, external_id, due_time FROM assignments").fetchall() == [("manual", None, "")]
    con.close()


def test_time_parsing_handles_utc_z():
    assert notion_mapping._parse_when("2026-11-22T10:00:00.000Z") == ("2026-11-22", "19:00")
    assert notion_mapping._parse_when("2026-11-22") == ("2026-11-22", "")
    assert notion_mapping._parse_when("") is None
