"""版6（スプレッドシート連携 第2段階：google_events.sheet_id・sheet_task_time）と
版7（「疲れた」ボタン：fatigue_marks）の構造の更新。版5の DB の複製から上げる（2026-12-03）"""
import sqlite3

import pytest
from sqlalchemy import create_engine

from app import migrate, models


def _v5_db(path):
    """いまの models で全部の表を作り、版6・版7で足すもの（列1つ・表2つ）を外して、版5の DB にする。
    いくつかの表に行を入れておく（上げたあとに同じ数が残るかを見る）"""
    engine = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(bind=engine)
    engine.dispose()
    con = sqlite3.connect(path)
    con.executescript("""
    DROP TABLE sheet_task_time;
    DROP TABLE fatigue_marks;
    ALTER TABLE google_events DROP COLUMN sheet_id;
    INSERT INTO settings VALUES ('block_enabled', 'true');
    INSERT INTO settings VALUES ('gcal_enabled', 'true');
    INSERT INTO activity_log (id, date, category, content, bgm, minutes, done_text, progress, focus, satisfaction, note,
                              credited_minutes)
        VALUES (1, '2026-12-02 10:00:00', '勉強', 'レポート', '', 50, '', '', '', '', '', 40),
               (2, '2026-12-02 12:00:00', '勉強', '数学', '', 30, '', '', '', '', '', NULL);
    INSERT INTO google_events (id, event_id, title, allday, date, end_date, start, "end", location, created,
                               recurring, owned_by_me)
        VALUES (1, 'ev1', '面接', 0, '2026-12-05', '2026-12-05', '10:00', '11:00', '', '2026-12-01T10:00:00', 0, 1),
               (2, 'ev2', '【大学・締切】レポート', 1, '2026-12-06', '2026-12-06', '', '', '', '', 0, 1);
    PRAGMA user_version = 5;
    """)
    con.commit()
    con.close()
    return create_engine("sqlite:///" + path.as_posix())


def _counts(con):
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                        "AND name NOT LIKE 'sqlite_%'").fetchall()]
    return {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


@pytest.fixture
def v5(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "v5.db"
    engine = _v5_db(path)
    con = sqlite3.connect(path)
    before = _counts(con)
    con.close()
    yield path, engine, before
    engine.dispose()


def test_upgrade_v5_to_v7_keeps_rows_and_adds_column_and_tables(v5):
    path, engine, before = v5
    assert migrate.SCHEMA_VERSION == 7
    assert migrate.upgrade(engine) == 7
    assert list((path.parent / "backups").glob("before_schema_v7_*.db"))   # 実行前の複製
    con = sqlite3.connect(path)
    assert con.execute("PRAGMA user_version").fetchone()[0] == 7
    after = _counts(con)
    # 既存の表の行の数は同じ。増えるのは2つの表だけ（中身は空）
    assert {k: v for k, v in after.items() if k not in ("sheet_task_time", "fatigue_marks")} == before
    assert after["sheet_task_time"] == 0 and after["fatigue_marks"] == 0
    # google_events.sheet_id：既存の行は ''（今までどおりの扱い）・NOT NULL・既定 ''
    info = {r[1]: r for r in con.execute('PRAGMA table_info("google_events")').fetchall()}
    assert info["sheet_id"][3] == 1 and info["sheet_id"][4] == "''"
    assert con.execute("SELECT sheet_id FROM google_events ORDER BY id").fetchall() == [("",), ("",)]
    # sheet_task_time の列・外部キー（activity_log・ON DELETE SET NULL）・索引・req_id の一意
    cols = [r[1] for r in con.execute('PRAGMA table_info("sheet_task_time")').fetchall()]
    assert cols == ["id", "log_id", "task_id", "task_name", "date", "minutes", "credited", "started_via", "req_id",
                    "state", "tries", "last_try", "sent_at", "error", "created_ts"]
    fks = con.execute('PRAGMA foreign_key_list("sheet_task_time")').fetchall()
    assert [(f[2], f[3], f[4], f[6]) for f in fks] == [("activity_log", "log_id", "id", "SET NULL")]
    idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index' "
                                     "AND tbl_name = 'sheet_task_time'").fetchall()}
    assert {"ix_sheet_task_time_task_id", "ix_sheet_task_time_date", "ix_sheet_task_time_state"} <= idx
    unique = [r for r in con.execute('PRAGMA index_list("sheet_task_time")').fetchall() if r[2] == 1]
    assert [con.execute(f'PRAGMA index_info("{r[1]}")').fetchall()[0][2] for r in unique] == ["req_id"]
    # fatigue_marks の列・索引
    cols = [r[1] for r in con.execute('PRAGMA table_info("fatigue_marks")').fetchall()]
    assert cols == ["id", "ts", "date", "source", "task", "category", "sheet_task_id", "started_ts", "elapsed_min",
                    "credited_min"]
    idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index' "
                                     "AND tbl_name = 'fatigue_marks'").fetchall()}
    assert "ix_fatigue_marks_date" in idx
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()
    assert migrate.upgrade(engine) == 7   # 2回目は何もしない


def test_sheet_task_time_log_delete_keeps_time_history(v5):
    """記録を消しても、結び付きの行（時間の履歴）は残り、log_id だけ NULL になる"""
    path, engine, _ = v5
    migrate.upgrade(engine)
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("INSERT INTO sheet_task_time (log_id, task_id, task_name, date, minutes, credited, started_via, req_id,"
                " state, tries, sent_at, error, created_ts) VALUES (1, 'T001', 'レポート', '2026-12-02', 50, 40,"
                " 'sheet_row', 'r1', 'sent', 1, '', '', 0)")
    con.execute("DELETE FROM activity_log WHERE id = 1")
    assert con.execute("SELECT log_id, credited FROM sheet_task_time").fetchall() == [(None, 40)]
    with pytest.raises(sqlite3.IntegrityError):   # 同じ req_id は2行にできない
        con.execute("INSERT INTO sheet_task_time (task_id, date, req_id) VALUES ('T001', '2026-12-02', 'r1')")
    con.close()


def test_upgrade_from_v6_adds_only_fatigue(v5):
    """版6まで済んだ DB（版7の承認の前に版6だけ入れた場合）からは、fatigue_marks だけが増える"""
    path, engine, before = v5
    con = sqlite3.connect(path, isolation_level=None)
    con.execute("BEGIN")
    migrate._upgrade_v6(con, engine)
    con.execute("PRAGMA user_version = 6")
    con.execute("COMMIT")
    con.close()
    assert migrate.upgrade(engine) == 7
    con = sqlite3.connect(path)
    after = _counts(con)
    assert set(after) - set(before) == {"sheet_task_time", "fatigue_marks"}
    con.close()
