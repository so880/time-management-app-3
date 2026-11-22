"""メール取り込み（mail_import）のテスト：通信の時間切れ・失敗は 502、過去メールの取り込みは二重に動かない、
Shift_JIS は cp932 で読む、日付は日本時間。Gmail には繋がない（IMAP は差し替え）"""
import base64
import threading

import pytest
from fastapi import HTTPException

from app import crud, mail_import


@pytest.fixture()
def db(empty_db):
    mail_import.ensure_mail_defaults(empty_db)
    crud.set_setting(empty_db, "mail_user", "me@example.com")
    crud.set_setting(empty_db, "mail_app_password", "abcd efgh ijkl mnop")
    crud.set_setting(empty_db, "mail_last_uid", 10)
    empty_db.commit()
    yield empty_db
    mail_import._backfill_running.clear()


class _Box:
    def __init__(self, fail_on=None):
        self.fail_on = fail_on
        self.logged_out = False

    def login(self, user, pw):
        if self.fail_on == "login":
            raise TimeoutError("timed out")

    def select(self, *a, **k):
        if self.fail_on == "select":
            raise OSError("connection reset")

    def uid(self, *a):
        return "OK", [b""]

    def logout(self):
        self.logged_out = True


def test_imap_has_timeout_and_connection_error_is_502(db, monkeypatch):
    seen = {}

    def connect(host, timeout=None):
        seen["timeout"] = timeout
        raise TimeoutError("timed out")
    monkeypatch.setattr(mail_import.imaplib, "IMAP4_SSL", connect)
    with pytest.raises(HTTPException) as e:
        mail_import.check_once(db)
    assert e.value.status_code == 502
    assert seen["timeout"] == mail_import.IMAP_TIMEOUT
    assert "TimeoutError" in crud.get_setting(db, "mail_status")["error"]


@pytest.mark.parametrize("where", ["login", "select"])
def test_failures_after_connect_are_502_and_close(db, monkeypatch, where):
    box = _Box(fail_on=where)
    monkeypatch.setattr(mail_import.imaplib, "IMAP4_SSL", lambda host, timeout=None: box)
    with pytest.raises(HTTPException) as e:
        mail_import.check_once(db)
    assert e.value.status_code == 502
    assert box.logged_out
    assert crud.get_setting(db, "mail_status")["error"]


def test_check_ok_records_status(db, monkeypatch):
    monkeypatch.setattr(mail_import.imaplib, "IMAP4_SSL", lambda host, timeout=None: _Box())
    assert mail_import.check_once(db)["ok"] is True
    st = crud.get_setting(db, "mail_status")
    assert st["error"] is None and st["checked"] == 0


def test_credentials():
    assert mail_import._credentials({"mail_user": " a@b ", "mail_app_password": "x y"}) == ("a@b", "xy")
    assert mail_import._credentials({"mail_user": "a@b", "mail_app_password": "　 "}) is None
    assert mail_import._credentials({}) is None


def test_backfill_cannot_start_twice(db, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow_worker(since):
        started.set()
        try:
            release.wait(5)
        finally:
            mail_import._backfill_running.clear()
    monkeypatch.setattr(mail_import, "_backfill_worker", slow_worker)
    body = mail_import.BackfillBody(since="2026-01-01")
    assert mail_import.mail_backfill(body, db)["ok"]
    assert mail_import._backfill_running.is_set()        # スレッドを起こす前に立っている
    with pytest.raises(HTTPException) as e:
        mail_import.mail_backfill(body, db)
    assert e.value.status_code == 400
    assert started.wait(5)
    release.set()
    for _ in range(100):
        if not mail_import._backfill_running.is_set():
            break
        threading.Event().wait(0.05)
    assert not mail_import._backfill_running.is_set()


def test_backfill_flag_is_always_cleared(db, monkeypatch):
    """取り込みが途中で失敗しても、実行中の印は必ず下ろす"""
    monkeypatch.setattr(mail_import, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    def connect(host, timeout=None):
        raise OSError("no network")
    monkeypatch.setattr(mail_import.imaplib, "IMAP4_SSL", connect)
    assert mail_import._try_start_backfill()
    mail_import._backfill_worker("2026-01-01")
    assert not mail_import._backfill_running.is_set()
    assert "接続" in crud.get_setting(db, "mail_status")["error"]


def test_shift_jis_is_read_as_cp932():
    text = "①ご利用金額～1,234円"
    raw = text.encode("cp932")
    assert mail_import._decode_bytes(raw, "Shift_JIS") == text
    subject = "=?shift_jis?B?" + base64.b64encode("ご利用のお知らせ①".encode("cp932")).decode() + "?="
    assert mail_import._decode_mime(subject) == "ご利用のお知らせ①"   # 以前は shift_jis で読んで ① が欠けた
    assert mail_import._decode_bytes("x".encode(), "unknown-charset") == "x"


def test_mail_date_is_jst():
    # 15:30 UTC の 11/7 は、日本では 11/8
    assert mail_import.mail_date_jst("Sat, 07 Nov 2026 15:30:00 +0000") == "2026-11-08"
    assert mail_import.mail_date_jst("Sun, 08 Nov 2026 00:10:00 +0900") == "2026-11-08"
    assert mail_import.mail_date_jst("壊れた日付") is None
    assert mail_import.mail_date_jst(None) is None


def test_amount_with_fullwidth_digits():
    r = mail_import.parse_usage_mail("ご利用のお知らせ", "ご利用金額：１，２３４円\nご利用先：ｾﾌﾞﾝ", "2026-11-08")
    assert r == {"date": "2026-11-08", "amount": 1234, "merchant": "セブン"}
