"""DB の版3（money_entries.original_detail）と、Amazon の突き合わせの取り消しで元の内容に戻すことのテスト。
一時フォルダの DB だけを使う（本物の DB は使わない）。"""
import sqlite3

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import migrate, models, money_api


def _v2_db(path):
    """版2の形（money_entries に original_detail がない）に既存の記録を入れた DB"""
    eng = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(eng)
    with sessionmaker(bind=eng)() as s:
        s.add(models.MoneyEntry(id=1, kind="spend", date="2026-11-01", amount=1200, category="日用品",
                                detail="Amazon: 洗剤", source="import"))
        s.add(models.MoneyEntry(id=2, kind="spend", date="2026-11-02", amount=800, category="その他",
                                detail="ＡＭＡＺＯＮ．ＣＯ．ＪＰ", source="mail"))
        s.commit()
    eng.dispose()
    con = sqlite3.connect(path)
    con.executescript("""
    ALTER TABLE money_entries DROP COLUMN original_detail;
    INSERT INTO settings VALUES ('block_enabled', 'true');
    PRAGMA user_version = 2;
    """)
    con.commit()
    con.close()


def test_upgrade_v3_adds_column_and_keeps_rows(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "v2.db"
    _v2_db(path)
    engine = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(engine)
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION   # 版3以降もまとめて上がる
    assert list((tmp_path / "backups").glob(f"before_schema_v{migrate.SCHEMA_VERSION}_*.db"))   # 実行前の複製
    con = sqlite3.connect(path)
    assert con.execute("SELECT id, detail, original_detail FROM money_entries ORDER BY id").fetchall() == [
        (1, "Amazon: 洗剤", None), (2, "ＡＭＡＺＯＮ．ＣＯ．ＪＰ", None)]
    con.close()
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION   # 2回目は何もしない
    s = sessionmaker(bind=engine)()
    # 版3より前に書き換えた記録（元の内容が分からない）は、従来どおり AMAZON.CO.JP に戻す
    # 版3からの突き合わせは元の内容を残し、取り消しで元に戻す
    money_api.patch_entry(2, money_api.PatchBody(detail="Amazon: 本", category="教養"), s)
    assert s.get(models.MoneyEntry, 2).original_detail == "ＡＭＡＺＯＮ．ＣＯ．ＪＰ"
    money_api.patch_entry(2, money_api.PatchBody(detail="Amazon: 本（上巻）"), s)   # 付け直しても最初の内容のまま
    assert s.get(models.MoneyEntry, 2).original_detail == "ＡＭＡＺＯＮ．ＣＯ．ＪＰ"
    assert money_api.reset_amazon_enrichment(s)["reset"] == 2
    rows = {r.id: (r.detail, r.original_detail, r.category) for r in s.query(models.MoneyEntry)}
    assert rows == {1: ("AMAZON.CO.JP", None, "その他"), 2: ("ＡＭＡＺＯＮ．ＣＯ．ＪＰ", None, "その他")}
    s.close()
    engine.dispose()
