"""テスト共通の準備（pytest が自動で読む）。

- empty_db / db … インメモリ SQLite（実データ backend/data には触れない）。どのスレッドからも同じ DB を見る（StaticPool）
- 自動で毎回行うこと（_isolate）:
  - PC のタイムゾーンの確認（policy.clock_ok）を「日本時間」にする（テストを動かす PC のタイムゾーンに左右されない）。
    日本時間でないときの動きを確かめるテストは、自分で monkeypatch し直す
  - ログ・特例の申請と決定・在席の記録のファイルを一時フォルダへ（実際の logs/ を読まない・書かない）
  - 小窓の状態・計測区間・在席の確かめ・勉強ではない状態の判定のメモリを空にする
  - ワーカーの合言葉のファイルを一時フォルダへ（合言葉は WORKER_SECRET。実際の backend/data に書かない）
- today … 「今日」（clock.today_str()。テストの途中で日付が変わっても、その時点の今日を返す）
- frozen_now … clock.now を決まった日時に固定する（例：frozen_now(datetime(2026, 11, 10, 12, 0))）
- at_time / now … clock.now と clock.timestamp の両方をその日時に固定する（at_time はその日時、now は UNIX 秒を返す）
- client … db を使う本体の TestClient（PC の中＝127.0.0.1 から。起動時の処理 lifespan は動かさない）
- gated … 在席判定オン・本番（席にいた分だけを数える日）にした db
- WORKER_HEADERS … ワーカーの合言葉の見出し（テストからは `from .conftest import WORKER_HEADERS`）
"""
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
DESKTOP = ROOT / "desktop"   # 常駐用（blocker.py・appctl.py・widget/ など）
SCRIPTS = ROOT / "scripts"   # 準備・運用（publish.py・diag.py）
for _d in (DESKTOP, SCRIPTS):
    if str(_d) not in sys.path:
        sys.path.append(str(_d))   # ワーカー・appctl.py・publish.py をテストから読むため

# ---- 本物の DB を開かない（2026-12-01 統合）----
# 以前は SessionLocal を差し替えていないテスト（test_activity・test_presence・test_restriction_loopholes・test_tab_api など）が、
# 実行したフォルダの backend/data/focus_cafe.db を開いていた（C:\Life_app で pytest を動かすと本物の DB）。
# 本体のモジュール（database の engine・SessionLocal）を読む前に、DB の置き場所を一時フォルダへ向ける。
# さらに sqlite3.connect を見張り、本物の DB のパスを開こうとしたら失敗させる（test_real_db_guard が確かめる）
import atexit  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402

from app import config as _config  # noqa: E402  （database より先に読む）

REAL_DB_FILE = Path(_config.DB_FILE).resolve()
TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="focuscafe-test-"))
atexit.register(shutil.rmtree, TEST_DATA_DIR, True)   # 終わったら一時フォルダを消す（使用中で消せなければそのまま）
_config.DATA_DIR = TEST_DATA_DIR
_config.DB_FILE = TEST_DATA_DIR / "focus_cafe.db"
_REAL_CONNECT = sqlite3.connect


def _is_real_db(database) -> bool:
    raw = os.fspath(database) if isinstance(database, (str, bytes, os.PathLike)) else ""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if raw.startswith("file:"):
        raw = raw[5:].split("?", 1)[0]
    if not raw or raw == ":memory:":
        return False
    return os.path.normcase(os.path.abspath(raw)) == os.path.normcase(str(REAL_DB_FILE))


def _guarded_connect(database, *args, **kwargs):
    if _is_real_db(database):
        raise AssertionError(f"テスト中に本物の DB（{REAL_DB_FILE}）を開こうとしました")
    return _REAL_CONNECT(database, *args, **kwargs)


sqlite3.connect = _guarded_connect

from app import (clock, config, crud, main, models, policy, presence_api, sessions, widget_api,  # noqa: E402
                 widget_sessions, widget_state, worker_secret)
from app.database import get_db  # noqa: E402
from app.services import activity, exemptions, presence  # noqa: E402

WORKER_SECRET = "test-worker-secret"
WORKER_HEADERS = {worker_secret.HEADER: WORKER_SECRET}


def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False)()


@pytest.fixture()
def empty_db():
    s = make_session()
    yield s
    s.close()


@pytest.fixture()
def db(empty_db):
    """何も入っていない DB（初期データが要るテストファイルは、empty_db を使って自分の db を作る）"""
    return empty_db


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "clock_ok", lambda: True)
    logs = tmp_path / "logs"
    monkeypatch.setattr(config, "LOG_DIR", logs)
    monkeypatch.setattr(exemptions, "LOGS", logs)
    monkeypatch.setattr(exemptions, "REQ_FILE", logs / "exemption_requests.json")
    monkeypatch.setattr(exemptions, "DEC_FILE", logs / "claude_exemptions.json")
    monkeypatch.setattr(exemptions, "UNLOCK_LOG", logs / "emergency_unlock.log")
    monkeypatch.setattr(presence_api, "PRESENCE_DIR", logs / "presence")
    presence_api.reset_memory()
    presence.reset_memory()
    activity.reset_memory()
    monkeypatch.setitem(worker_secret._state, "path", tmp_path / "data" / "worker_secret.txt")
    monkeypatch.setitem(worker_secret._state, "value", WORKER_SECRET)
    try:
        import appctl
        monkeypatch.setattr(appctl, "LOGS", logs)
    except ImportError:
        pass
    widget_sessions.reset_cache()
    widget_api.widget.reset()
    widget_state.forget_stop()
    sessions.reset_records()
    yield
    widget_sessions.reset_cache()
    widget_api.widget.reset()


@pytest.fixture()
def today() -> str:
    return clock.today_str()


@pytest.fixture()
def frozen_now(monkeypatch):
    """clock.now をその日時に固定する関数を返す"""
    def freeze(at: datetime) -> datetime:
        monkeypatch.setattr(clock, "now", lambda: at)
        return at
    return freeze


@pytest.fixture()
def at_time(monkeypatch):
    """clock.now / clock.timestamp をその日時に固定する関数（その日時を返す）"""
    def freeze(when: datetime) -> datetime:
        monkeypatch.setattr(clock, "now", lambda: when)
        monkeypatch.setattr(clock, "timestamp", lambda: when.timestamp())
        return when
    return freeze


@pytest.fixture()
def now(at_time):
    """at_time と同じ。UNIX 秒を返す"""
    return lambda when: at_time(when).timestamp()


@pytest.fixture()
def client(db):
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app, base_url="http://127.0.0.1")
    main.app.dependency_overrides.clear()


@pytest.fixture()
def gated(db):
    """在席判定オン・本番（席にいた分だけを数える日）"""
    crud.set_setting(db, presence.KEY_ENABLED, True)
    crud.set_setting(db, presence.KEY_ENFORCE, {"from": "2000-01-01", "stop_from": "", "calibrated_at": ""})
    db.commit()
    return db
