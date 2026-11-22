"""家計の取り込みの重複の数え方（CSV の一括登録・利用通知メールで共通の money_core.DupCounter）のテスト。

同じ日に同じ店で同じ金額を2回買った記録は2件とも残る。登録済みの分だけを重複として飛ばす。
"""
from email.message import EmailMessage

from sqlalchemy import select

from app import mail_import, models, money_api, money_core


def _spend(db):
    return sorted((r.date, r.amount, r.detail, r.source) for r in db.execute(
        select(models.MoneyEntry).where(models.MoneyEntry.kind == "spend")).scalars())


def _add(db, date, amount, detail, source="mail"):
    db.add(models.MoneyEntry(kind="spend", date=date, amount=amount, category="食費", detail=detail,
                             created_at=0, source=source))
    db.commit()


def test_dup_counter_consumes_one_per_existing():
    rows = [models.MoneyEntry(kind="spend", date="2026-11-01", amount=500.0, detail="コンビニ"),
            models.MoneyEntry(kind="income", date="2026-11-01", amount=500.0, detail="コンビニ")]
    c = money_core.DupCounter(rows)
    c = money_core.DupCounter(rows)
    assert c.already("2026-11-01", 500, "コンビニ") is True
    assert c.already("2026-11-01", 500, "コンビニ") is False         # 2回目は新しい記録（収入の行は数えない）


def test_csv_bulk_keeps_two_identical_purchases(db):
    _add(db, "2026-11-01", 500.0, "コンビニ")      # メールで1件だけ登録済み
    body = money_api.BulkBody(items=[money_api.BulkItem(date="2026-11-01", amount=500, category="食費", detail="コンビニ"),
                                     money_api.BulkItem(date="2026-11-01", amount=500, category="食費", detail="コンビニ")])
    r = money_api.bulk_create(body, db)
    assert r["added"] == 1 and r["skipped"] == 1
    assert len(_spend(db)) == 2
    assert money_api.bulk_create(body, db)["added"] == 0   # もう一度取り込んでも増えない


def test_mail_import_keeps_two_identical_purchases(db, monkeypatch):
    def msg(i):
        m = EmailMessage()
        m["From"] = "card@example.com"
        m["Subject"] = f"利用のお知らせ {i}"
        m.set_content("x")
        return m
    monkeypatch.setattr(mail_import, "_fetch_messages", lambda box, chunk: [msg(u) for u in chunk])
    monkeypatch.setattr(mail_import, "parse_usage_mail",
                        lambda subject, body, fallback: {"date": "2026-11-02", "amount": 800, "merchant": "カフェ"})
    checked, added, _ = mail_import._import_uids(None, db, [1, 2], ["card@example.com"], {})
    db.commit()
    assert (checked, added) == (2, 2)                       # 同じ日・同じ店・同じ金額の2回の利用
    checked, added, _ = mail_import._import_uids(None, db, [1, 2], ["card@example.com"], {})
    db.commit()
    assert added == 0 and len(_spend(db)) == 2               # 同じメールを読み直しても増えない
