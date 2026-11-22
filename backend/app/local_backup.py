"""DB の複製（外部送信なし）。日次のバックアップと、構造の変更（migrate.upgrade）の前の複製で共通。

- backup_to(dst, src) … SQLite 公式のバックアップ API（Connection.backup）で src を dst に複製する（使用中でも整合性が保たれる）
- backup_once / backup_loop … backend/data/backups/focus_cafe_YYYY-MM-DD.db を1日1回作り、直近 KEEP 世代だけ残す
Gドライブへの同期は 2026-11 に廃止（デスクトップ1台・本人のみの利用）。
"""
import logging
import sqlite3
from pathlib import Path

from . import clock, config, loops

logger = logging.getLogger(__name__)

KEEP = 7
CHECK_SECONDS = 3600


def backup_dir() -> Path:
    """複製の置き場所（backend/data/backups）。テストで config.DATA_DIR を差し替えられるよう、呼ぶたびに組み立てる"""
    return config.DATA_DIR / "backups"


def backup_to(dst: Path, src: Path | str | None = None) -> Path:
    """src（既定は本体の DB）を dst に複製する。src は読み取り専用で開く。dst のフォルダは作る"""
    src = Path(src) if src else config.DB_FILE
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    try:
        d = sqlite3.connect(str(dst))
        try:
            with d:
                s.backup(d)
        finally:
            d.close()
    finally:
        s.close()
    return dst


def backup_once() -> Path | None:
    """今日の分が無ければ作る。作ったファイルのパス（既にあれば・DB が無ければ None）"""
    if not config.DB_FILE.exists():
        return None
    dst_path = backup_dir() / f"focus_cafe_{clock.today_str()}.db"
    if dst_path.exists():
        return None
    backup_to(dst_path)
    # 古い世代を消す
    for old in sorted(backup_dir().glob("focus_cafe_*.db"))[:-KEEP]:
        try:
            old.unlink()
        except OSError:
            logger.exception("古いバックアップ %s を消せません", old)
    return dst_path


def backup_loop() -> None:
    """起動の2分後から CHECK_SECONDS ごとに確かめる（失敗は loops.run_forever が記録して次回また試す）"""
    loops.run_forever(120, CHECK_SECONDS, backup_once, name="日次バックアップ")
