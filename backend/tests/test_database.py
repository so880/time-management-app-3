"""DB の接続の設定（database.py）のテスト。一時フォルダのファイル DB を使う（backend/data には触れない）。

- どの接続にも busy_timeout（ロック中は待つ）と外部キーの確認
- 本体の engine は WAL。ワーカーと同じ読み取り専用（mode=ro）の接続で、書き込み中でも読める
- 複製（local_backup.backup_to）は -wal にある変更も含めて完全に写る
"""
import sqlite3

from sqlalchemy import create_engine, text

from app import database, local_backup


def _engine(path):
    eng = create_engine("sqlite:///" + path.as_posix(), connect_args={"check_same_thread": False})
    database.use_wal(eng)
    return eng


def test_every_connection_has_busy_timeout_and_foreign_keys(tmp_path):
    eng = _engine(tmp_path / "a.db")
    with eng.connect() as c:
        assert c.execute(text("PRAGMA busy_timeout")).scalar() == database.BUSY_TIMEOUT_MS
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert c.execute(text("PRAGMA journal_mode")).scalar() == "wal"
    eng.dispose()


def test_read_only_worker_reads_wal_db_while_writing(tmp_path):
    path = tmp_path / "b.db"
    eng = _engine(path)
    with eng.begin() as c:
        c.execute(text("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)"))
        c.execute(text("INSERT INTO settings VALUES ('gate_today', '1')"))
    with eng.connect() as w:
        w.execute(text("BEGIN IMMEDIATE"))       # 書き込みのロックを持ったまま
        w.execute(text("UPDATE settings SET value='2'"))
        ro = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1)
        assert ro.execute("SELECT value FROM settings").fetchone() == ("1",)   # 待たずに確定済みの値が読める
        ro.close()
        w.execute(text("COMMIT"))
    # 本体の接続が開いたまま（-wal に変更が残っている）でも、複製には最新の値が入る
    keep = eng.connect()
    dst = local_backup.backup_to(tmp_path / "copy.db", path)
    con = sqlite3.connect(dst)
    assert con.execute("SELECT value FROM settings").fetchone() == ("2",)
    con.close()
    keep.close()
    eng.dispose()
