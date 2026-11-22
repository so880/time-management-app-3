"""就活（jobs_api）のテスト：会社に紐づかない予定の一覧（I-H1）・応募先の削除で日程とメモも消える（I-L8）・被り検知"""
from datetime import datetime

import pytest
from sqlalchemy import select

from app import jobs_api, models


@pytest.fixture()
def db(empty_db, frozen_now):
    frozen_now(datetime(2026, 11, 10, 9, 0))
    return empty_db


def _app(db, company="A社", priority=2):
    return jobs_api.create_app(jobs_api.AppBody(company=company, priority=priority), db)


def _event(db, app_id, date, label="面接", end=""):
    return jobs_api.create_event(jobs_api.EventBody(applicationId=app_id, label=label, date=date, endDate=end), db)


def test_standalone_events_are_listed(db):
    a = _app(db)
    _event(db, a["id"], "2026-11-12")
    ev = _event(db, 0, "2026-11-13", label="合同説明会")   # 0 = 会社に紐づかない（DB では NULL）
    assert ev["applicationId"] == 0
    assert db.get(models.JobEvent, ev["id"]).application_id is None
    out = jobs_api.list_apps(db)
    assert [e["label"] for e in out["standalone"]] == ["合同説明会"]
    assert out["standalone"][0]["company"] == ""
    assert [e["label"] for e in out["applications"][0]["events"]] == ["面接"]


def test_delete_app_cascades_events_and_docs(db):
    a = _app(db)
    other = _app(db, "B社")
    _event(db, a["id"], "2026-11-12")
    _event(db, other["id"], "2026-11-12")
    jobs_api.create_doc(jobs_api.DocBody(applicationId=a["id"], title="ES", body="x"), db)
    jobs_api.delete_app(a["id"], db)
    db.expire_all()
    assert db.get(models.JobApplication, a["id"]) is None
    assert [e.application_id for e in db.execute(select(models.JobEvent)).scalars()] == [other["id"]]
    assert db.execute(select(models.JobDoc)).scalars().all() == []


def test_delete_missing_app_is_ok(db):
    assert jobs_api.delete_app(999, db) == {"ok": True}


def test_conflicts_sorted_by_priority_and_ignore_same_company_choices(db):
    low = _app(db, "低", priority=3)
    high = _app(db, "高", priority=1)
    _event(db, low["id"], "2026-11-12")
    _event(db, high["id"], "2026-11-12")
    _event(db, 0, "2026-11-20", label="単独")
    c = jobs_api.find_conflicts(db)
    assert len(c) == 1
    assert [e["company"] for e in c[0]["events"]] == ["高", "低"]
    # 同じ会社の候補日どうしは被りにしない
    _event(db, low["id"], "2026-11-15")
    _event(db, low["id"], "2026-11-15")
    assert len(jobs_api.find_conflicts(db)) == 1


def test_past_events_are_not_conflicts(db):
    a, b = _app(db), _app(db, "B社")
    _event(db, a["id"], "2026-11-01")
    _event(db, b["id"], "2026-11-01")
    assert jobs_api.find_conflicts(db) == []


def test_create_event_validates(db):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        _event(db, 0, "2026/11/12")
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        _event(db, 999, "2026-11-12")
    assert e.value.status_code == 404
