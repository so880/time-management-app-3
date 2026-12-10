"""DB の初期化と構造の更新。

- seed_settings      … 新しい DB（settings が空）に初期設定を入れる
- ensure_new_columns … 【凍結】2026-11 までに後から追加した列を既存の表に足す（create_all は既存の表を変えないため）。
                       これ以上は書き足さない（中身も変えない：既存の DB のデータが変わるため）
- upgrade            … 表・列の追加と作り直し・データの移し替えなど、構造の変更（PRAGMA user_version で1回だけ。
                       実行前に backend/data/backups/ に DB を複製する）。**新しい構造の変更はすべてここに版を足す**
- cleanup_legacy_todo / migrate_roulette_items … 2026-09 の統合の後始末（古い DB のときだけ動く）

旧版（Streamlit 版の settings.json / activity_log.csv / session_state.json）からの取り込みは
2026-11-06 に削除した（取り込みは済んでおり、元のファイルは C:\\Life_app_archive に移した）。
"""
import json
import sqlite3

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateIndex, CreateTable

from . import clock, crud, local_backup, models
from .config import DEFAULT_SETTINGS


def normalize_settings(saved: dict) -> dict:
    """保存済み設定を初期設定に重ね、欠けているキーを補う"""
    s = DEFAULT_SETTINGS.copy()
    s.update(saved)
    s["study_dur_min"] = 30   # 下限は常に30分で固定
    s.setdefault("block_process_list", [])
    s.setdefault("block_enabled", True)
    return s


def seed_settings(db: Session) -> None:
    """settings が空（新しい DB）なら初期設定を入れる（commit は呼び出し側）"""
    if not crud.settings_is_empty(db):
        return
    for key, value in normalize_settings({}).items():
        crud.set_setting(db, key, value)


def ensure_new_columns(engine) -> None:
    """【凍結・2026-11 までの分】後から追加した列を既存テーブルに足す（簡易マイグレーション）。

    SQLAlchemy の create_all は「既存テーブルへの列追加」をしないため、ここで不足列を ALTER TABLE で補う。
    古い DB を最新にするために残しているだけで、ここには書き足さない（中身も変えない）。
    これからの列の追加・変更は upgrade に版（_upgrade_vN）を足す（実行前に DB を複製し、1回だけ・まとめて行う）。
    """
    insp = inspect(engine)
    tables = insp.get_table_names()

    def add_if_missing(table, column, ddl) -> None:
        if table not in tables:
            return
        cols = [c["name"] for c in insp.get_columns(table)]
        if column not in cols:
            with engine.begin() as con:
                con.execute(text(f"ALTER TABLE {table} ADD COLUMN {ddl}"))

    add_if_missing("assignments", "recurring_id", "recurring_id INTEGER")
    add_if_missing("assignments", "category", "category VARCHAR(20) DEFAULT '大学' NOT NULL")
    add_if_missing("assignments", "focus", "focus BOOLEAN DEFAULT 0 NOT NULL")
    add_if_missing("assignments", "enabled", "enabled BOOLEAN DEFAULT 1 NOT NULL")
    # 2026-09-22：起動時の「今日の必須」画面（タグ・締切・ルーレット項目との紐づけ）
    add_if_missing("todo_items", "tag", "tag VARCHAR(30) DEFAULT '' NOT NULL")
    add_if_missing("todo_items", "due_date", "due_date VARCHAR(10) DEFAULT '' NOT NULL")
    add_if_missing("todo_items", "asg_id", "asg_id INTEGER")
    add_if_missing("schedule_blocks", "room", "room VARCHAR(100) DEFAULT '' NOT NULL")
    add_if_missing("life_events", "note", "note TEXT DEFAULT '' NOT NULL")
    add_if_missing("job_events", "choice", "choice INTEGER DEFAULT 0 NOT NULL")
    add_if_missing("life_events", "done", "done BOOLEAN DEFAULT 0 NOT NULL")
    # 2026-11-07：面接などの特例から「繰り返しの予定」「他人からの招待」を除くため（空＝不明＝特例にしない）
    add_if_missing("google_events", "recurring", "recurring BOOLEAN")
    add_if_missing("google_events", "owned_by_me", "owned_by_me BOOLEAN")


def cleanup_legacy_todo(db: Session, engine) -> None:
    """やること統合（2026-09）の後始末。残骸があるときだけ動く（何度呼んでも同じ結果。settings・時間割の削除の commit は
    呼び出し側。古い表の削除だけは engine の別のトランザクションで行う）。

    - 旧テーブル habit_checks を削除（記録は todo_completions に移行済み）
    - 時間割の category="習慣" ブロックを削除（習慣は todo_items に移行済み）
    - 廃止した settings キーを削除
    """
    settings = crud.get_all_settings(db)
    if not settings.get("todo_v1_migrated"):
        return  # todo_items への移行（todo_v1_migrated）が済んでいないDBでは触らない
    legacy_keys = ("required_tasks", "required_tasks_min", "aux_tasks", "low_gear",
                   "mustdo_list", "mustdo_list_disabled", "periodic_tasks",
                   "habit_min_actions", "habit_started", "gate_v2_migrated")
    # 残骸があるときだけ動く（フラグ方式だと、旧コードが再生成した残骸を取りこぼすため）
    has_table = "habit_checks" in inspect(engine).get_table_names()
    old_blocks = db.execute(
        select(models.ScheduleBlock).where(models.ScheduleBlock.category == "習慣")
    ).scalars().all()
    old_keys = [k for k in legacy_keys if k in settings]
    if not has_table and not old_blocks and not old_keys:
        return
    if has_table:
        with engine.begin() as con:
            con.execute(text("DROP TABLE IF EXISTS habit_checks"))
    for r in old_blocks:
        db.delete(r)
    for key in old_keys:
        row = db.get(models.Setting, key)
        if row is not None:
            db.delete(row)


def migrate_roulette_items(db: Session) -> None:
    """通常勉強／重点（settings のリスト）を assignments（ルーレット項目）へ移す。1回だけ（commit は呼び出し側）。

    - study_list → 期限なし・タグ「その他」、focus_study_list → 重点
    - 各 _disabled に入っていたものは enabled=False
    - 旧タグ「私生活」→「私用」に読み替え
    - 移行後、settings の study_list / focus_study_list とその _disabled を削除
    """
    settings = crud.get_all_settings(db)
    if settings.get("roulette_v1_migrated"):
        return
    now = clock.now_str()
    have = {a.title for a in db.execute(select(models.Assignment)).scalars().all()}
    for key, focus in (("study_list", False), ("focus_study_list", True)):
        disabled = set(settings.get(f"{key}_disabled") or [])
        for t in settings.get(key) or []:
            t = str(t).strip()
            if not t or t in have:
                continue
            db.add(models.Assignment(title=t, due_date="", progress=0, note="", created=now,
                                     category="その他", focus=focus, enabled=t not in disabled))
            have.add(t)
    for a in db.execute(select(models.Assignment)
                        .where(models.Assignment.category == "私生活")).scalars().all():
        a.category = "私用"
    for key in ("study_list", "study_list_disabled", "focus_study_list", "focus_study_list_disabled"):
        row = db.get(models.Setting, key)
        if row is not None:
            db.delete(row)
    crud.set_setting(db, "roulette_v1_migrated", True)


# =====================================================================
# DB の構造の更新（PRAGMA user_version で何回目まで済んだかを記録し、各段階を1回だけ実行する）
# =====================================================================
SCHEMA_VERSION = 7

# 使われなくなった設定（2026-11-06 依頼者の承認）。読むコードが無いことを確認済み
DEAD_SETTING_KEYS = (
    "game_window", "game_window_date",                       # ゲームの時間帯は policy.GAME_WINDOW に固定
    "toeic_date", "toeic_name", "intern_date", "intern_name",  # 目標は goals に移行済み
    "daily_hours_toeic", "daily_hours_intern",
    "daily_window",                                           # daily_routine に移行済み
    "phone_inbox_path",                                       # Gドライブ経由の取り込みは廃止
    "gate_seed_done",                                         # 初回シードは削除
    "liquid_glass_enabled",                                   # 旧レイアウトは削除
)

# 外部キーを付けるために作り直す表（親 → 子の順。SQLite は既存の表に外部キーを足せないため）
FK_TABLES = ("assignments", "todo_items", "todo_completions", "schedule_cancellations",
             "job_events", "job_docs")


def _backup_db(raw_path: str, label: str) -> str:
    """構造を変える前に DB を丸ごと複製する（local_backup.backup_to と同じ方法）。複製先を返す"""
    dst = local_backup.backup_dir() / f"before_{label}_{clock.now().strftime('%Y%m%d_%H%M%S')}.db"
    return str(local_backup.backup_to(dst, raw_path))


def _upgrade_v1(con, engine) -> None:
    """2026-11-06（依頼者の承認済み）：
    1. 参照先の無い行の片づけ（存在しない「毎週の項目」への紐づけ 等）
    2. 外部キー付きで6つの表を作り直す（SQLite 公式の手順：新しい表を作って写し、古い表を消して名前を戻す）
    3. 索引の追加（PC記録・履歴・やること・完了記録）
    4. settings に入れていた記録を専用の表へ（解除申請・特例の申請・Google の予定）
    5. 習慣ごとの設定（habit_options）を「習慣名」ではなく「習慣の番号」で持つ
    6. 今日の勉強時間・気分転換時間の列を削除（activity_log の合計に一本化）
    7. 使われなくなった設定の削除
    con は sqlite3 の接続（autocommit。呼び出し側が BEGIN/COMMIT する）"""

    def setting(key):
        row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row[0])
        except ValueError:
            return None

    def drop_setting(key) -> None:
        con.execute("DELETE FROM settings WHERE key = ?", (key,))

    # ---- 1. 参照先の無い行 ----
    con.execute("UPDATE assignments SET recurring_id = NULL WHERE recurring_id IS NOT NULL "
                "AND recurring_id NOT IN (SELECT id FROM recurring_assignments)")
    con.execute("UPDATE todo_items SET asg_id = NULL WHERE asg_id IS NOT NULL "
                "AND asg_id NOT IN (SELECT id FROM assignments)")
    con.execute("DELETE FROM todo_completions WHERE item_id NOT IN (SELECT id FROM todo_items)")
    con.execute("DELETE FROM schedule_cancellations WHERE block_id NOT IN (SELECT id FROM schedule_blocks)")
    # 就活：0 は「会社に紐づかない予定」の意味だった → NULL で表す
    con.execute("UPDATE job_events SET application_id = NULL WHERE application_id = 0 "
                "OR application_id NOT IN (SELECT id FROM job_applications)")
    con.execute("DELETE FROM job_docs WHERE application_id NOT IN (SELECT id FROM job_applications)")

    # ---- 2. 外部キー付きで作り直す ----
    dialect = engine.dialect
    for name in FK_TABLES:
        table = models.Base.metadata.tables[name]
        old_cols = [r[1] for r in con.execute(f'PRAGMA table_info("{name}")').fetchall()]
        cols = [c.name for c in table.columns if c.name in old_cols]
        ddl = str(CreateTable(table).compile(dialect=dialect)).strip()
        prefix = f"CREATE TABLE {name} "
        if not ddl.startswith(prefix):
            raise RuntimeError(f"表の定義の形が想定と違います: {ddl[:60]}")
        con.execute(f"CREATE TABLE {name}__new " + ddl[len(prefix):])
        col_list = ", ".join(f'"{c}"' for c in cols)
        con.execute(f'INSERT INTO {name}__new ({col_list}) SELECT {col_list} FROM "{name}"')
        con.execute(f'DROP TABLE "{name}"')
        con.execute(f'ALTER TABLE {name}__new RENAME TO "{name}"')

    # ---- 3. 索引（作り直した表の索引と、既存の表への追加） ----
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()}
    for table in models.Base.metadata.sorted_tables:
        for idx in table.indexes:
            if idx.name not in have:
                con.execute(str(CreateIndex(idx).compile(dialect=dialect)))

    # ---- 4. settings の記録 → 専用の表 ----
    # 過去の移行（版を上げる処理）なので、gates の既定値は policy.ALL_GATES ではなく当時の値を直接書く
    # （後で定数を変えても、過去の移行の結果が変わらないように）
    for e in setting("emergency_unlocks") or []:
        if not isinstance(e, dict):
            continue
        appr = e.get("approved")
        con.execute("INSERT INTO unlock_requests (ts, reason, gates, start, \"end\", approved, judge) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (str(e.get("ts") or "")[:19], str(e.get("reason") or ""), str(e.get("gates") or "game+site"),
                     str(e.get("start") or ""), str(e.get("end") or ""),
                     None if appr is None else bool(appr), str(e.get("judge") or "")))
    drop_setting("emergency_unlocks")
    for r in setting("exemption_requests") or []:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        d = r.get("decision") or {}
        con.execute("INSERT OR IGNORE INTO exemption_requests (id, created, date, start, \"end\", minutes, company, "
                    "kind, evidence, status, decision_reason, decision_at, decision_by, over_cap) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (str(r["id"]), str(r.get("created") or ""), str(r.get("date") or ""),
                     str(r.get("start") or ""), str(r.get("end") or ""), int(r.get("minutes") or 0),
                     str(r.get("company") or ""), str(r.get("kind") or ""), str(r.get("evidence") or ""),
                     str(r.get("status") or "pending"), str(d.get("reason") or ""), str(d.get("at") or ""),
                     str(d.get("by") or ""), bool(r.get("over_cap"))))
    drop_setting("exemption_requests")
    box = setting("gcal_google_events")
    if isinstance(box, dict):
        for ev in box.get("events") or []:
            if not isinstance(ev, dict) or not ev.get("date"):
                continue
            con.execute("INSERT INTO google_events (event_id, title, allday, date, end_date, start, \"end\", "
                        "location, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (str(ev.get("id") or ""), str(ev.get("title") or ""), bool(ev.get("allday")),
                         str(ev["date"]), str(ev.get("endDate") or ev["date"]), str(ev.get("start") or ""),
                         str(ev.get("end") or ""), str(ev.get("location") or ""), str(ev.get("created") or "")))
        meta = {k: box.get(k) or "" for k in ("fetched", "start", "end", "calendar")}
        con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    ("gcal_google_pull", json.dumps(meta, ensure_ascii=False)))
    drop_setting("gcal_google_events")

    # ---- 5. 習慣ごとの設定：習慣名 → 習慣の番号 ----
    opts = setting("habit_options")
    if isinstance(opts, dict):
        ids = {t: i for i, t in con.execute("SELECT id, title FROM todo_items WHERE kind = 'habit'").fetchall()}
        new = {}
        for k, v in opts.items():
            if str(k).isdigit():
                new[str(k)] = v
            elif k in ids:
                new[str(ids[k])] = v
            # 消えた習慣の設定は持ち越さない
        con.execute("UPDATE settings SET value = ? WHERE key = 'habit_options'",
                    (json.dumps(new, ensure_ascii=False),))

    # ---- 6. 勉強時間・気分転換時間の列（activity_log の合計に一本化） ----
    cols = [r[1] for r in con.execute('PRAGMA table_info("daily_state")').fetchall()]
    for c in ("study_time_total", "refresh_time_total"):
        if c in cols:
            con.execute(f'ALTER TABLE daily_state DROP COLUMN "{c}"')

    # ---- 7. 使われなくなった設定 ----
    for k in DEAD_SETTING_KEYS:
        drop_setting(k)


def _upgrade_v2(con, engine) -> None:
    """2026-11-08（Notion 連携。依頼者の承認済みの設計）：
    1. assignments に4列を足す：source（既定 'manual'）・external_id（NULL）・external_edited（''）・due_time（''）
       既存の行はすべて「アプリで作った項目」（source='manual'、Notion とのつながりなし、期限の時刻なし）になり、
       抽選・期限・完了の動きは変わらない
    2. external_id の一意の索引（NULL の行は対象外）
    3. notion_events の表（Notion から読み取った予定。取り込みのたびに入れ替える）
    版0から上げるときは版1の作り直しで新しい形の表ができているので、ある列・表・索引は作らない"""
    cols = [r[1] for r in con.execute('PRAGMA table_info("assignments")').fetchall()]
    for name, ddl in (("source", "source VARCHAR(10) DEFAULT 'manual' NOT NULL"),
                      ("external_id", "external_id VARCHAR(64)"),
                      ("external_edited", "external_edited VARCHAR(40) DEFAULT '' NOT NULL"),
                      ("due_time", "due_time VARCHAR(5) DEFAULT '' NOT NULL")):
        if name not in cols:
            con.execute(f"ALTER TABLE assignments ADD COLUMN {ddl}")
    dialect = engine.dialect
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if "notion_events" not in tables:
        con.execute(str(CreateTable(models.Base.metadata.tables["notion_events"]).compile(dialect=dialect)))
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()}
    for name in ("assignments", "notion_events"):
        for idx in models.Base.metadata.tables[name].indexes:
            if idx.name not in have:
                con.execute(str(CreateIndex(idx).compile(dialect=dialect)))


def _upgrade_v3(con, engine) -> None:
    """2026-11-08（依頼者の承認）：money_entries に original_detail（NULL 可）を足す。
    Amazon の注文との突き合わせで内容を商品名に書き換えるとき、元の内容を残し、取り消しで元に戻すため。
    既存の行はすべて NULL＝「元の内容は分からない」（取り消しは従来どおり「AMAZON.CO.JP」に戻す）"""
    cols = [r[1] for r in con.execute('PRAGMA table_info("money_entries")').fetchall()]
    if "original_detail" not in cols:
        con.execute("ALTER TABLE money_entries ADD COLUMN original_detail TEXT")


def _upgrade_v4(con, engine) -> None:
    """2026-11-10（依頼者の承認：在席の確かめ）：
    1. presence_minutes の表（カメラの在席判定の1分ごとの結果。主キー date＋minute）を作る
    2. activity_log に credited_minutes（NULL 可）を足す：習慣の完了・勉強目標に数えた分。
       既存の行はすべて NULL＝「この変更の前の記録」で、従来どおり minutes をそのまま数える（既存の数字は変わらない）
    logs/presence/*.json（以前の在席の記録）は移さない（判定には使わず、画面の過去の表示にだけ読む）"""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if "presence_minutes" not in tables:
        con.execute(str(CreateTable(models.Base.metadata.tables["presence_minutes"]).compile(dialect=engine.dialect)))
    cols = [r[1] for r in con.execute('PRAGMA table_info("activity_log")').fetchall()]
    if "credited_minutes" not in cols:
        con.execute("ALTER TABLE activity_log ADD COLUMN credited_minutes INTEGER")


def _upgrade_v5(con, engine) -> None:
    """2026-11-11（依頼者の承認：勉強ではない状態の判定。表を1つだけ）：
    activity_samples の表（約2秒ごとの数値・判定・段階・評価のラベル・本人の答え）と、その索引（date＋ts）を作る。
    既存の表・列は変えない（既存のデータ・数え方は変わらない。段階の設定が無い間は「評価」で、判定はしない）"""
    dialect = engine.dialect
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    table = models.Base.metadata.tables["activity_samples"]
    if "activity_samples" not in tables:
        con.execute(str(CreateTable(table).compile(dialect=dialect)))
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()}
    for idx in table.indexes:
        if idx.name not in have:
            con.execute(str(CreateIndex(idx).compile(dialect=dialect)))


def _create_table_and_indexes(con, engine, name: str) -> None:
    """models の表 name と、その索引を作る（ある表・索引は作らない）"""
    dialect = engine.dialect
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    table = models.Base.metadata.tables[name]
    if name not in tables:
        con.execute(str(CreateTable(table).compile(dialect=dialect)))
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()}
    for idx in table.indexes:
        if idx.name not in have:
            con.execute(str(CreateIndex(idx).compile(dialect=dialect)))


def _upgrade_v6(con, engine) -> None:
    """2026-12-03（依頼者の承認：スプレッドシート連携 第2段階）：
    1. google_events に sheet_id（VARCHAR(20) NOT NULL DEFAULT ''）を足す：シートの写しが作った予定の印（行の ID）。
       既存の行はすべて ''＝今までどおりの扱い（この表は5分ごとに全部入れ替えるので、次の読み取りで値が入る）
    2. sheet_task_time の表（シートのやることと計測の結び付き・送った状態）と、その索引（task_id・date・state）を作る。
       既存の表・行は変えない"""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if "google_events" in tables:
        cols = [r[1] for r in con.execute('PRAGMA table_info("google_events")').fetchall()]
        if "sheet_id" not in cols:
            con.execute("ALTER TABLE google_events ADD COLUMN sheet_id VARCHAR(20) DEFAULT '' NOT NULL")
    _create_table_and_indexes(con, engine, "sheet_task_time")


def _upgrade_v7(con, engine) -> None:
    """2026-12-03（依頼者の決定 5「疲れた」ボタン。表を1つだけ。本番に入れる前に依頼者の承認をもらう）：
    fatigue_marks の表（押した時刻・計測していた項目・始めてからの分・その時点の数えた分）と、その索引（date）を作る。
    既存の表・行は変えない"""
    _create_table_and_indexes(con, engine, "fatigue_marks")


UPGRADES = {1: _upgrade_v1, 2: _upgrade_v2, 3: _upgrade_v3, 4: _upgrade_v4, 5: _upgrade_v5, 6: _upgrade_v6,
            7: _upgrade_v7}


def upgrade(engine) -> int:
    """DB の構造を最新にする（起動時に create_all の後で呼ぶ）。新しい DB は create_all で最新の形に
    なっているので、版番号だけ進める。既存の DB は、構造を変える前に backups/ に複製してから実行する。
    各段階は1つのトランザクション（途中で失敗したら元のまま）。戻り値は実行後の版"""
    raw_path = engine.url.database
    con = sqlite3.connect(raw_path, isolation_level=None)   # 自分で BEGIN / COMMIT する
    try:
        ver = con.execute("PRAGMA user_version").fetchone()[0]
        if ver >= SCHEMA_VERSION:
            return ver
        fresh = con.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0
        if fresh:
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return SCHEMA_VERSION
        backup = _backup_db(raw_path, f"schema_v{SCHEMA_VERSION}")
        # 表の作り直しの間は外部キーの確認を止める（SQLite 公式の手順。トランザクションの外で切り替える）
        con.execute("PRAGMA foreign_keys = OFF")
        for v in range(ver + 1, SCHEMA_VERSION + 1):
            con.execute("BEGIN")
            try:
                UPGRADES[v](con, engine)
                bad = con.execute("PRAGMA foreign_key_check").fetchall()
                if bad:
                    raise RuntimeError(f"外部キーの不整合が残っています: {bad[:5]}")
                con.execute(f"PRAGMA user_version = {v}")
                con.execute("COMMIT")
            except Exception as e:
                con.execute("ROLLBACK")
                raise RuntimeError(f"DB の更新（版 {v}）に失敗しました。DB は元のままです（複製: {backup}）") from e
        con.execute("PRAGMA foreign_keys = ON")
        return SCHEMA_VERSION
    finally:
        con.close()
