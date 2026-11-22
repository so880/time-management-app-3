"""DBアクセス層（接続部分）。

FastAPI公式ドキュメントの「SQL (Relational) Databases」の構成に準拠。
ここだけを書き換えれば、将来 SQLite → PostgreSQL に差し替えられる
（DATABASE_URL を postgresql:// に変え、engine の connect_args を外すだけ）。
"""
import logging
import sqlite3
from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import DB_FILE

logger = logging.getLogger(__name__)

# SQLite のデータベースURL（ファイル1個）
SQLALCHEMY_DATABASE_URL = "sqlite:///" + DB_FILE.as_posix()

# check_same_thread=False は SQLite + FastAPI の公式推奨設定
# （複数リクエストから同じ接続を使えるようにする。SQLite のみ必要）
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
)

BUSY_TIMEOUT_MS = 5000   # 別の接続（ワーカー・バックアップ・別のスレッド）が書いている間、待つ長さ


# SQLite は接続ごとに外部キーの確認を有効にする必要がある（SQLAlchemy 公式ドキュメントの方法）
# https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#foreign-key-support
# あわせて busy_timeout（ロック中はすぐ失敗せずに待つ）も接続ごとに設定する
@event.listens_for(Engine, "connect")
def _sqlite_foreign_keys(dbapi_connection, connection_record) -> None:
    if isinstance(dbapi_connection, sqlite3.Connection):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cur.close()


def use_wal(target_engine: Engine) -> None:
    """その engine の接続を WAL（先行書き込みログ）にする。読む側（ワーカーの読み取り専用の接続）が
    書く側を待たせず、書く側も読む側を待たない。WAL は DB ファイルに残る設定なので、一度切り替えれば以後も WAL。
    - ワーカーは file:...?mode=ro で開く。WAL の DB も読み取り専用で読める（-wal・-shm はフォルダに作られる）
    - 複製は SQLite のバックアップ API（local_backup.backup_to）なので、-wal の中身も含めて完全に写る。
      DB ファイルだけを手でコピーすると、-wal にある最近の変更が入らないことがある（コピーは backups/ の複製を使う）
    - 切り替えに失敗しても（ほかの接続が使用中など）、従来の形のまま動かす"""
    @event.listens_for(target_engine, "connect")
    def _wal(dbapi_connection, connection_record) -> None:
        if not isinstance(dbapi_connection, sqlite3.Connection):
            return
        try:
            dbapi_connection.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            logger.warning("SQLite を WAL にできませんでした（従来の形のまま使います）", exc_info=True)


use_wal(engine)


# セッション（DBとの会話1回分）の工場
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """全テーブル定義（models.py）の親クラス"""
    pass


def get_db() -> Iterator[Session]:
    """FastAPI の Depends で使う、リクエストごとのDBセッション"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
