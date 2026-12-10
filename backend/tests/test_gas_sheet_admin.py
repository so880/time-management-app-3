"""第3部（シートの切り替えと準備）を、本体の API（PC の中からだけ）から Apps Script の PC の口で行う（2026-12-03）。
手で実行するツール tools/sheet_setup_run.py が使う。合言葉は本体が持っている値を本体の中で使う（ツールは知らない）。
Apps Script は作りもの（本物の Google は呼ばない）。
"""
import importlib.util
import json

import pytest

from app import crud, gcal_sync

TOKEN = "pc-token-for-test"
URL = "https://script.google.com/macros/s/test/exec"
SHEET = "s" * 44
REMOTE = {"Tailscale-User-Login": "someone", "X-Forwarded-For": "100.64.0.2"}


class FakeGas:
    def __init__(self, old_version=False):
        self.calls: list[dict] = []
        self.old_version = old_version

    def __call__(self, url, payload, timeout=None):
        self.calls.append(dict(payload))
        self.timeouts = getattr(self, "timeouts", []) + [timeout]
        if payload.get("token") != TOKEN:
            return {"ok": False, "error": "bad token (script test)"}
        if self.old_version and payload["action"] in ("sheet_self_check", "sheet_prepare_tabs", "sheet_id_set"):
            return {"ok": False, "error": "unknown action"}
        if payload["action"] == "sheet_self_check":
            return {"ok": True, "lines": ["== 自己点検 ==", "タブ「やること」：見出し OK"],
                    "summary": {"sheet_set": True, "sheet_name": "やること", "triggers": 1}}
        if payload["action"] == "sheet_id_set":
            return {"ok": True, "sheet": "設定済み", "name": "やること", "changed": True}
        return {"ok": True, "action_seen": payload["action"]}


@pytest.fixture()
def gas(db, monkeypatch):
    crud.set_setting(db, "gas_url", URL)
    crud.set_setting(db, "gas_token", TOKEN)
    db.commit()
    fake = FakeGas()
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    return fake


@pytest.mark.parametrize("step,action", sorted(gcal_sync.SHEET_STEPS.items()))
def test_each_step_calls_its_action_with_pc_token(client, gas, step, action):
    body = {"sheet_id": SHEET} if step == "sheet-id" else None
    r = client.post(f"/api/gcal/sheet/{step}", json=body)
    assert r.status_code == 200, r.text
    sent = gas.calls[-1]
    assert sent["action"] == action
    assert sent["token"] == TOKEN
    assert sent["req_id"]                       # 書く口は req_id が要る（同じ依頼を2回実行しない）
    assert TOKEN not in r.text                  # 返事に合言葉を出さない
    # Apps Script の1回の実行の上限（6分）まで待つ（ふつうの呼び出しの60秒では、取り込みの候補づくりが切れる）
    assert gas.timeouts[-1] == gcal_sync.SHEET_GAS_TIMEOUT >= 360


def test_tool_waits_longer_than_backend():
    assert _tool().TIMEOUT_SEC > gcal_sync.SHEET_GAS_TIMEOUT


def test_sheet_id_is_checked_before_sending(client, gas):
    for bad in ("", "short", "a/b" * 15, "x" * 101):
        r = client.post("/api/gcal/sheet/sheet-id", json={"sheet_id": bad})
        assert r.status_code == 422, bad
    assert gas.calls == []
    r = client.post("/api/gcal/sheet/sheet-id", json={"sheet_id": SHEET})
    assert r.json()["name"] == "やること"
    assert SHEET not in r.text
    # URL を貼っても ID だけを取り出す
    client.post("/api/gcal/sheet/sheet-id", json={"sheet_id": f"https://docs.google.com/spreadsheets/d/{SHEET}/edit#gid=0"})
    assert gas.calls[-1]["sheet_id"] == SHEET


def test_unknown_step(client, gas):
    assert client.post("/api/gcal/sheet/sync_events").status_code == 404
    assert gas.calls == []


def test_not_from_phone(client, gas):
    r = client.post("/api/gcal/sheet/check", headers=REMOTE)
    assert r.status_code == 403
    assert gas.calls == []


def test_old_apps_script(client, db, monkeypatch):
    crud.set_setting(db, "gas_url", URL)
    crud.set_setting(db, "gas_token", TOKEN)
    db.commit()
    monkeypatch.setattr(gcal_sync, "_post_gas", FakeGas(old_version=True))
    r = client.post("/api/gcal/sheet/check")
    assert r.status_code == 502
    assert "古い" in r.json()["detail"]


def test_not_configured(client, monkeypatch):
    monkeypatch.setattr(gcal_sync, "_post_gas", FakeGas())
    assert client.post("/api/gcal/sheet/check").status_code == 400


# ---------- 手で実行するツール ----------
def _tool():
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "tools" / "sheet_setup_run.py"
    spec = importlib.util.spec_from_file_location("sheet_setup_run", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tool_prints_lines_and_never_takes_a_token(monkeypatch, capsys):
    tool = _tool()
    sent = []

    def fake_post(path, body, timeout=0):
        sent.append((path, body))
        if path.endswith("/check") or path.endswith("/status"):
            return {"ok": True, "lines": ["== 自己点検 ==", "タブ「やること」：見出し OK"],
                    "summary": {"sheet_set": True, "sheet_name": "やること", "triggers": 1, "halted": False}}
        return {"ok": True, "candidates": 12, "skipped": {"すでに予定タブにある": 3}}

    monkeypatch.setattr(tool, "post", fake_post)
    assert tool.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "タブ「やること」：見出し OK" in out
    assert tool.main(["import-preview"]) == 0
    out = capsys.readouterr().out
    assert "candidates" in out and "12" in out
    assert tool.main(["status"]) == 0
    assert "やること" in capsys.readouterr().out
    assert [p for p, _ in sent] == ["/api/gcal/sheet/check", "/api/gcal/sheet/import-preview", "/api/gcal/sheet/status"]
    assert all("token" not in json.dumps(b or {}) for _, b in sent)
    with pytest.raises(SystemExit):
        tool.main(["--token", "x", "check"])     # 合言葉は引数で受け取らない
    with pytest.raises(SystemExit):
        tool.main(["sync_events"])               # 決まった段階だけ


def test_tool_prints_error_text_as_is(monkeypatch, capsys):
    tool = _tool()
    msg = "PC からはトリガーを作れませんでした（x）。Apps Script のエディタで sheetInstallTriggers を選んで「実行」してください"
    monkeypatch.setattr(tool, "post", lambda path, body, timeout=0: {"ok": False, "error": msg})
    assert tool.main(["triggers"]) == 1
    assert msg in capsys.readouterr().out

    def raise_api(path, body, timeout=0):
        raise tool.appctl.ApiError(502, json.dumps({"detail": "Apps Script側エラー: " + msg}, ensure_ascii=False))
    monkeypatch.setattr(tool, "post", raise_api)
    assert tool.main(["triggers"]) == 1
    assert msg in capsys.readouterr().out


def test_tool_reads_sheet_id_without_echo(monkeypatch, capsys):
    tool = _tool()
    sent = []
    monkeypatch.setattr(tool, "post", lambda path, body, timeout=0: sent.append((path, body)) or
                        {"ok": True, "sheet": "設定済み", "name": "やること"})
    monkeypatch.setattr(tool.getpass, "getpass", lambda prompt="": SHEET)
    assert tool.main(["sheet-id"]) == 0
    out = capsys.readouterr().out
    assert SHEET not in out
    assert sent == [("/api/gcal/sheet/sheet-id", {"sheet_id": SHEET})]
