"""設定の初期値（migrate.normalize_settings）と DB の構造の更新（migrate.upgrade）のテスト"""
import json
import sqlite3

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import crud, migrate, models


def test_study_dur_min_is_always_30():
    s = migrate.normalize_settings({"study_dur_min": 10})
    assert s["study_dur_min"] == 30


def test_missing_keys_are_filled():
    s = migrate.normalize_settings({})
    assert s["block_enabled"] is True
    assert s["block_process_list"] == []
    assert "goals" in s
    for k in migrate.DEAD_SETTING_KEYS:
        assert k not in s   # 使われなくなった設定は初期値にも無い


def _old_db(path):
    """2026-11-06 より前の形の DB を作る（外部キーなし・settings に記録・勉強時間の列あり）"""
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY, value TEXT);
    CREATE TABLE recurring_assignments (id INTEGER PRIMARY KEY, title VARCHAR(200), weekday INTEGER, enabled BOOLEAN);
    CREATE TABLE assignments (id INTEGER PRIMARY KEY, title VARCHAR(200), due_date VARCHAR(10), progress INTEGER,
        note TEXT, created VARCHAR(19), recurring_id INTEGER, category VARCHAR(20), focus BOOLEAN, enabled BOOLEAN);
    CREATE TABLE todo_items (id INTEGER PRIMARY KEY, kind VARCHAR(10), title VARCHAR(200), date VARCHAR(10),
        weekdays VARCHAR(20), every_days INTEGER, start VARCHAR(5), "end" VARCHAR(5), min_action TEXT,
        enabled BOOLEAN, created VARCHAR(19), sort INTEGER, tag VARCHAR(30), due_date VARCHAR(10), asg_id INTEGER);
    CREATE TABLE todo_completions (id INTEGER PRIMARY KEY, item_id INTEGER, date VARCHAR(10), at VARCHAR(5),
        level VARCHAR(10), CONSTRAINT uq_todo_completion UNIQUE (item_id, date));
    CREATE TABLE schedule_blocks (id INTEGER PRIMARY KEY, weekday INTEGER, start VARCHAR(5), "end" VARCHAR(5),
        title VARCHAR(100), category VARCHAR(30), enabled BOOLEAN, room VARCHAR(100));
    CREATE TABLE schedule_cancellations (id INTEGER PRIMARY KEY, date VARCHAR(10), block_id INTEGER);
    CREATE TABLE job_applications (id INTEGER PRIMARY KEY, company VARCHAR(100), title VARCHAR(200), kind VARCHAR(10),
        status VARCHAR(20), priority INTEGER, submitted TEXT, note TEXT, created VARCHAR(19));
    CREATE TABLE job_events (id INTEGER PRIMARY KEY, application_id INTEGER, label VARCHAR(100), date VARCHAR(10),
        end_date VARCHAR(10), start VARCHAR(5), "end" VARCHAR(5), choice INTEGER);
    CREATE TABLE job_docs (id INTEGER PRIMARY KEY, application_id INTEGER, title VARCHAR(100), body TEXT);
    CREATE TABLE daily_state (id INTEGER PRIMARY KEY, target_date VARCHAR(10), page VARCHAR(20), current_task TEXT,
        start_time FLOAT, study_time_total INTEGER, refresh_time_total INTEGER, target_value INTEGER,
        target_locked BOOLEAN, last_was_refresh BOOLEAN, force_study_only BOOLEAN, mock_exam_done BOOLEAN,
        pending_review TEXT, sos_task TEXT, rolled_options TEXT);
    INSERT INTO assignments VALUES (1, '課題', '', 0, '', '', 99, 'その他', 0, 1);      -- 存在しない毎週の項目
    INSERT INTO todo_items VALUES (1, 'habit', '筋トレ', NULL, '0', NULL, '05:30', '07:00', '', 1, '', 0, '', '', NULL);
    INSERT INTO todo_items VALUES (2, 'must', 'ES', '2026-11-06', NULL, NULL, '', '', '', 1, '', 0, '', '', 77);
    INSERT INTO todo_completions VALUES (1, 1, '2026-11-06', '07:00', 'full');
    INSERT INTO todo_completions VALUES (2, 55, '2026-11-06', '07:00', 'full');           -- 消えた項目の完了
    INSERT INTO job_events VALUES (1, 0, '合同説明会', '2026-11-20', '', '', '', 0);
    INSERT INTO daily_state VALUES (1, '2026-11-06', 'dashboard', NULL, NULL, 30, 0, 180, 0, 0, 0, 0, NULL, NULL, NULL);
    """)
    rows = {
        "emergency_unlocks": [{"ts": "2026-11-01 10:00:00", "reason": "r", "gates": "game", "start": "10:00",
                               "end": "11:00", "approved": False, "judge": "no"}, {"ts": "2026-10-01 09:00:00"}],
        "exemption_requests": [{"id": "ab12cd34", "created": "2026-11-01 10:00:00", "date": "2026-11-10",
                                "start": "10:00", "end": "11:00", "minutes": 60, "company": "テスト株式会社",
                                "kind": "面接", "evidence": "メール", "status": "approved",
                                "decision": {"reason": "ok", "at": "x", "by": "claude"}}],
        "gcal_google_events": {"fetched": "2026-11-06 10:00", "start": "2026-10-30", "end": "2027-01-06",
                               "calendar": "me", "events": [{"id": "g1", "title": "面接", "allday": False,
                                                             "date": "2026-11-10", "endDate": "2026-11-10",
                                                             "start": "10:00", "end": "11:00", "location": "",
                                                             "created": "2026-11-01T10:00:00"}]},
        "habit_options": {"筋トレ": {"record_only": True}, "消えた習慣": {"record_only": True}},
        "game_window": {"start": "10:00", "end": "03:00"},
        "toeic_date": "2026-05-24",
        "liquid_glass_enabled": True,
        "block_enabled": True,
    }
    con.executemany("INSERT INTO settings VALUES (?, ?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in rows.items()])
    con.commit()
    con.close()


def test_upgrade_v1_moves_data_and_adds_foreign_keys(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)   # バックアップの置き場所
    path = tmp_path / "old.db"
    _old_db(path)
    engine = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(engine)   # 起動時と同じ順（新しい表を作ってから upgrade）
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION
    assert list((tmp_path / "backups").glob(f"before_schema_v{migrate.SCHEMA_VERSION}_*.db"))   # 実行前の複製
    con = sqlite3.connect(path)
    q = lambda sql: con.execute(sql).fetchall()   # noqa: E731
    assert q("PRAGMA user_version")[0][0] == migrate.SCHEMA_VERSION
    assert q("PRAGMA foreign_key_check") == []
    # 外部キーが付いている
    assert {r[2] for r in q("PRAGMA foreign_key_list(todo_completions)")} == {"todo_items"}
    assert {r[2] for r in q("PRAGMA foreign_key_list(todo_items)")} == {"assignments"}
    # 参照先の無い行の片づけ
    assert q("SELECT recurring_id FROM assignments") == [(None,)]
    assert q("SELECT asg_id FROM todo_items WHERE id = 2") == [(None,)]
    assert q("SELECT item_id FROM todo_completions") == [(1,)]
    assert q("SELECT application_id FROM job_events") == [(None,)]
    # 記録の移し替え
    assert len(q("SELECT * FROM unlock_requests")) == 2
    assert q("SELECT approved FROM unlock_requests ORDER BY ts") == [(None,), (0,)]
    assert q("SELECT id, status, decision_reason FROM exemption_requests") == [("ab12cd34", "approved", "ok")]
    assert q("SELECT event_id, created FROM google_events") == [("g1", "2026-11-01T10:00:00")]
    keys = {r[0] for r in q("SELECT key FROM settings")}
    assert not keys & {"emergency_unlocks", "exemption_requests", "gcal_google_events", "game_window",
                       "toeic_date", "liquid_glass_enabled"}
    assert "gcal_google_pull" in keys and "block_enabled" in keys
    # 習慣ごとの設定は習慣の番号で（消えた習慣の分は持ち越さない）
    assert json.loads(q("SELECT value FROM settings WHERE key = 'habit_options'")[0][0]) == {"1": {"record_only": True}}
    # 勉強時間の列は無い
    cols = {r[1] for r in q("PRAGMA table_info(daily_state)")}
    assert "study_time_total" not in cols and "refresh_time_total" not in cols
    con.close()
    # 2回目は何もしない
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION


def test_upgrade_on_new_db_only_sets_version(tmp_path):
    path = tmp_path / "new.db"
    engine = create_engine("sqlite:///" + path.as_posix())
    models.Base.metadata.create_all(engine)
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION
    assert not (tmp_path / "backups").exists()


def test_backup_to_and_daily_backup(tmp_path, monkeypatch):
    """構造の変更の前の複製と日次バックアップは同じ backup_to（置き場所は config.DATA_DIR/backups）"""
    from app import config, local_backup
    src = tmp_path / "focus_cafe.db"
    con = sqlite3.connect(src)
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_FILE", src)
    out = local_backup.backup_once()
    assert out is not None and out.parent == tmp_path / "backups"
    c2 = sqlite3.connect(out)
    assert c2.execute("SELECT x FROM t").fetchall() == [(1,)]
    c2.close()
    assert local_backup.backup_once() is None   # 1日1回


def test_cleanup_legacy_does_not_write_flag(tmp_path):
    """後始末は残骸があるときだけ動き、読まれない旗（todo_v1_cleanup_done）を書かない"""
    from sqlalchemy.orm import sessionmaker

    from app import crud
    engine = create_engine("sqlite:///" + (tmp_path / "x.db").as_posix())
    models.Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    crud.set_setting(db, "todo_v1_migrated", True)
    crud.set_setting(db, "required_tasks", ["古い"])
    db.commit()
    migrate.cleanup_legacy_todo(db, engine)
    s = crud.get_all_settings(db)
    assert "required_tasks" not in s and "todo_v1_cleanup_done" not in s
    db.close()
    engine.dispose()


def test_upgrade_v4_adds_presence_table_and_credited_column(tmp_path, monkeypatch):
    """版4（2026-11-10 在席の確かめ）：presence_minutes の表と activity_log.credited_minutes。既存の記録はそのまま（NULL）"""
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "v3.db"
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY, value TEXT);
    CREATE TABLE activity_log (id INTEGER PRIMARY KEY, date VARCHAR(19), category VARCHAR(30), content TEXT,
        bgm VARCHAR(50), minutes INTEGER, done_text TEXT, progress VARCHAR(10), focus VARCHAR(10),
        satisfaction VARCHAR(10), note TEXT);
    INSERT INTO settings VALUES ('block_enabled', 'true');
    INSERT INTO activity_log VALUES (1, '2026-11-09 10:00:00', '勉強', '数学', '', 50, '', '', '', '', '');
    PRAGMA user_version = 3;
    """)
    con.commit()
    con.close()
    engine = create_engine("sqlite:///" + path.as_posix())
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION   # 版4（と、その後の版）まで上がる
    assert list((tmp_path / "backups").glob(f"before_schema_v{migrate.SCHEMA_VERSION}_*.db"))   # 実行前の複製
    con = sqlite3.connect(path)
    assert con.execute("SELECT minutes, credited_minutes FROM activity_log").fetchall() == [(50, None)]
    cols = [r[1] for r in con.execute("PRAGMA table_info(presence_minutes)").fetchall()]
    assert cols == ["date", "minute", "state", "samples", "detected", "dark", "brightness_median", "liveness_ok"]
    pk = [r[1] for r in con.execute("PRAGMA table_info(presence_minutes)").fetchall() if r[5]]
    assert pk == ["date", "minute"]
    con.close()
    # この変更の前の記録は、数える分（credited_minutes が NULL）も minutes のまま
    s = sessionmaker(bind=engine)()
    assert crud.study_minutes(s, "2026-11-09") == 50
    s.close()
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION   # 2回目は何もしない


def test_upgrade_v5_adds_activity_samples_only(tmp_path, monkeypatch):
    """版5（2026-11-11 勉強ではない状態の判定）：activity_samples の表と索引だけを足す。既存の表・行はそのまま"""
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "v4.db"
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE settings (key VARCHAR(100) PRIMARY KEY, value TEXT);
    CREATE TABLE presence_minutes (date VARCHAR(10), minute VARCHAR(5), state VARCHAR(1), samples INTEGER,
        detected INTEGER, dark INTEGER, brightness_median FLOAT, liveness_ok BOOLEAN, PRIMARY KEY (date, minute));
    INSERT INTO settings VALUES ('block_enabled', 'true');
    INSERT INTO presence_minutes VALUES ('2026-11-10', '10:00', 'P', 30, 30, 0, 100.0, 1);
    PRAGMA user_version = 4;
    """)
    con.commit()
    con.close()
    engine = create_engine("sqlite:///" + path.as_posix())
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION   # 版5（と、その後の版）まで上がる
    assert list((tmp_path / "backups").glob(f"before_schema_v{migrate.SCHEMA_VERSION}_*.db"))
    con = sqlite3.connect(path)
    cols = [r[1] for r in con.execute("PRAGMA table_info(activity_samples)").fetchall()]
    assert cols == ["id", "date", "ts", "stage", "label", "cand", "verdict", "answer", "face_score", "face_w",
                    "face_cx", "face_cy", "pose_score", "shoulder_w", "shoulder_cy", "head_pitch", "head_drop",
                    "hands", "phone_score", "phone_hand", "idle_sec"]
    idx = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index' "
                                     "AND tbl_name = 'activity_samples'").fetchall()]
    assert "ix_activity_samples_date_ts" in idx
    assert con.execute("SELECT * FROM presence_minutes").fetchall() == [("2026-11-10", "10:00", "P", 30, 30, 0, 100.0, 1)]
    tables = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall())
    # 版5で増えるのは activity_samples だけ（sheet_task_time は版6、fatigue_marks は版7）
    assert tables == ["activity_samples", "fatigue_marks", "presence_minutes", "settings", "sheet_task_time"]
    con.close()
    assert migrate.upgrade(engine) == migrate.SCHEMA_VERSION   # 2回目は何もしない
