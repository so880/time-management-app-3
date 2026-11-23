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
"""
import sys
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
DESKTOP = ROOT / "desktop"   # 常駐用（blocker.py・appctl.py・widget/ など）
SCRIPTS = ROOT / "scripts"   # 準備・運用（publish.py・diag.py）
for _d in (DESKTOP, SCRIPTS):
    if str(_d) not in sys.path:
        sys.path.append(str(_d))   # ワーカー・appctl.py・publish.py をテストから読むため

from app import clock, config, models, policy, presence_api, widget_api, widget_sessions, worker_secret  # noqa: E402
from app.services import activity, exemptions, presence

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
