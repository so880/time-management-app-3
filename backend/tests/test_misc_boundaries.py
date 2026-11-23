"""部品の境目の整理のテスト：廃止した静止画の道・PC の記録の送り直し・小窓と本体で共通の長さ・stop_guard の申請。"""
import pytest
from fastapi.testclient import TestClient

import appctl
from app import config, main, models, policy, presence_api, widget_sessions
from app.services import habit_options
from app.life_pc import PcSessionBody, PcSessionsBatch, add_pc_sessions


def test_webcam_still_feature_is_gone(db):
    """時刻入り静止画（logs/webcam/）と一覧画像の機能は廃止（2026-11-19 依頼者の決定：画像は保存しない）。
    配信・一覧・作成の道はどれも無く、以前の設定の行が残っていてもワーカーへの設定に出さない"""
    client = TestClient(main.app, base_url="http://127.0.0.1")
    assert client.get("/webcam/summary_1999-01-01.jpg").status_code == 404
    assert client.get("/api/webcam/days").status_code == 404
    assert client.post("/api/webcam/summary", json={"date": ""}).status_code in (404, 405)
    assert not hasattr(appctl, "WEBCAM_DIR") and not hasattr(config.appctl(), "WEBCAM_DIR")
    assert not hasattr(presence_api, "WEBCAM_DIR")
    from app import crud
    crud.set_setting(db, "webcam_log_enabled", True)   # 以前の行が残っている
    db.commit()
    assert "webcam_log" not in habit_options.presence_config(db)


def test_resume_limit_is_shared():
    from widget import state
    assert widget_sessions.CHAIN_GAP_SEC == state.RESUME_LIMIT_SEC == policy.WIDGET_RESUME_LIMIT_SEC == 600


def test_pc_sessions_resend_is_deduplicated(db):
    a = PcSessionBody(start_ts=1000.0, end_ts=1060.0, app="chrome.exe", title="A")
    b = PcSessionBody(start_ts=1060.0, end_ts=1100.0, app="code.exe", title="B")
    assert add_pc_sessions(PcSessionsBatch(sessions=[a, b, a]), db)["count"] == 2
    longer = PcSessionBody(start_ts=1000.0, end_ts=1090.0, app="chrome.exe", title="A2")
    assert add_pc_sessions(PcSessionsBatch(sessions=[a, longer]), db)["count"] == 0   # 送り直し
    rows = db.query(models.PcSession).order_by(models.PcSession.start_ts).all()
    assert [(r.start_ts, r.end_ts, r.app) for r in rows] == [(1000.0, 1090.0, "chrome.exe"), (1060.0, 1100.0, "code.exe")]
    bad = PcSessionBody(start_ts=5.0, end_ts=5.0, app="x.exe")
    assert add_pc_sessions(PcSessionsBatch(sessions=[bad]), db)["count"] == 0


def test_stop_guard_request_unlock_uses_appctl(monkeypatch):
    import stop_guard
    sent = {}

    def ok(path, body, timeout=3.0, method="POST"):
        sent.update(path=path, body=body, timeout=timeout)
        return {"approved": True, "judge": "必要と判断"}
    monkeypatch.setattr(stop_guard.appctl, "api_post", ok)
    assert stop_guard.request_unlock("理由", "game+site", "10:00", "11:00") == (True, "必要と判断")
    assert sent["path"] == "/api/gate/emergency_unlock" and sent["timeout"] == 60
    assert sent["body"] == {"reason": "理由", "gates": "game+site", "start": "10:00", "end": "11:00"}

    def refused(*a, **k):
        raise appctl.ApiError(429, '{"detail": "今日の申請は2回までです"}')
    monkeypatch.setattr(stop_guard.appctl, "api_post", refused)
    assert stop_guard.request_unlock("理由", "game", "10:00", "11:00") == (False, "受け付けられません：今日の申請は2回までです")

    def down(*a, **k):
        raise OSError("refused")
    monkeypatch.setattr(stop_guard.appctl, "api_post", down)
    approved, msg = stop_guard.request_unlock("理由", "game", "10:00", "11:00")
    assert approved is False and "本体に接続できません" in msg


@pytest.mark.parametrize("name", ["site_blocker", "lock_notice"])
def test_ctypes_declared_only_in_winapi(name):
    from pathlib import Path
    src = (Path(appctl.DESKTOP_DIR) / f"{name}.py").read_text(encoding="utf-8")
    assert "import ctypes" not in src and "windll" not in src


def test_policy_endpoint_shape():
    """GET /api/policy は決まった形だけを返す（値は policy.py / config.py の1か所から。秘密を含めない）"""
    from fastapi.testclient import TestClient
    r = TestClient(main.app, base_url="http://127.0.0.1").get("/api/policy")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"game_window", "exempt_kinds", "exempt_margin_min", "short_task_threshold_min",
                         "goal_cap", "job_statuses", "roulette_deadline_days"}
    assert body["game_window"] == {"start": "07:00", "end": "21:00"} == policy.GAME_WINDOW
    assert body["exempt_kinds"] == list(policy.EXEMPT_KINDS)
    assert body["exempt_margin_min"] == policy.EXEMPT_MARGIN_MIN == 60
    assert body["short_task_threshold_min"] == config.SHORT_TASK_THRESHOLD_MIN == 40
    assert body["goal_cap"] == config.GOAL_CAP == 6
    from app import jobs_api
    assert body["job_statuses"] == list(config.JOB_STATUSES) == jobs_api.STATUSES
