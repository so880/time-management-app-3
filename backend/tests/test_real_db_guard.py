"""テストが本物の DB（実行したフォルダの backend/data/focus_cafe.db）を開かないことの見張り（2026-12-01 統合）。
conftest が本体のモジュールを読む前に DB の置き場所を一時フォルダへ向け、sqlite3.connect を見張っている"""
import sqlite3

import pytest

from app import config, database

from .conftest import REAL_DB_FILE, TEST_DATA_DIR


def test_engine_and_session_use_test_folder():
    url = str(database.engine.url)
    assert str(TEST_DATA_DIR.as_posix()) in url
    assert REAL_DB_FILE.as_posix() not in url
    assert config.DB_FILE.parent == TEST_DATA_DIR


def test_opening_real_db_path_fails():
    with pytest.raises(AssertionError, match="本物の DB"):
        sqlite3.connect(str(REAL_DB_FILE))
    with pytest.raises(AssertionError, match="本物の DB"):
        sqlite3.connect(f"file:{REAL_DB_FILE.as_posix()}?mode=ro", uri=True)


def test_session_local_without_override_does_not_touch_real_db():
    with database.SessionLocal() as db:
        db.connection()   # 一時フォルダの DB を開く（本物なら見張りで失敗する）
