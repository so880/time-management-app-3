"""PC の合言葉（gas_token・Apps Script の TOKEN_PC）を、誰も値を見ずに入れ替える（2026-12-03）。

流れ：本体が新しい値（英数字 64 文字・secrets）を作る → SQLite に「入れ替えの途中」（gas_token_pending）として残す →
Apps Script の token_rotate で送る → 新しい値で token_confirm（確定。ここで古い値は通らなくなる）→ gas_token を書き換える。
途中で通信が切れても、どちらかの値で必ずつながる（確定したのに返事が届かなかったときは、次の呼び出しで本体が取り戻す）。
制限中は今までの「Google 連携の URL・合言葉の変更」と同じ判定で 423。PC の中からだけ。値は画面にも返事にも出さない。
Apps Script は作りもの（gcal_sync._post_gas を差し替える。本物の Google は呼ばない）。
"""
import json
import re

import pytest

from app import clock, crud, gcal_sync, http_json, secret_keys
from app.services import gate

OLD = "old-token-for-test"
URL = "https://script.google.com/macros/s/test/exec"
REMOTE = {"Tailscale-User-Login": "someone", "X-Forwarded-For": "100.64.0.2"}


class FakeGas:
    """gas_bridge.gs の token_rotate / token_confirm をまねる。fail[action] = 'before'（届かない）/'after'（処理したが返事が届かない）"""

    def __init__(self, pc=OLD, old_version=False):
        self.pc = pc
        self.next = None
        self.old_version = old_version
        self.fail: dict[str, str] = {}
        self.calls: list[dict] = []
        self.race_confirm = 0   # 次の n 回の確定：確定はするが、重なった後の1本の返事（bad token）を返す（直す前の Apps Script）

    def __call__(self, url, payload):
        self.calls.append(dict(payload))
        mode = self.fail.pop(payload["action"], None)
        if mode == "before":
            raise http_json.HttpError("接続できません: TimeoutError")
        out = self._handle(payload)
        if mode == "after":
            raise http_json.HttpError("接続できません: TimeoutError")
        return out

    def _handle(self, p):
        token, action = p.get("token"), p["action"]
        if token == self.pc:
            role = "PC"
        elif self.next and token == self.next:
            role = "PC_NEXT"
        else:
            return {"ok": False, "error": "bad token (script test)"}
        if role == "PC_NEXT" and action != "token_confirm":
            return {"ok": False, "error": "unknown action"}
        if action in ("token_rotate", "token_confirm") and self.old_version:
            return {"ok": False, "error": "unknown action"}
        if action == "token_rotate":
            new = p["new_token"]
            assert re.fullmatch(r"[A-Za-z0-9]{48,128}", new)
            assert new != self.pc
            self.next = new
            return {"ok": True, "pending": True, "expires_sec": 600}
        if action == "token_confirm":
            if role == "PC":
                return {"ok": True, "confirmed": True, "already": True}
            self.pc, self.next = self.next, None
            if self.race_confirm:
                self.race_confirm -= 1
                return {"ok": False, "error": "bad token (script test)"}
            return {"ok": True, "confirmed": True}
        if action == "list_events":
            return {"ok": True, "events": [], "calendar": "main"}
        return {"ok": False, "error": "unknown action"}


@pytest.fixture(autouse=True)
def _reset_mismatch():
    gcal_sync.reset_token_mismatch()
    yield
    gcal_sync.reset_token_mismatch()


@pytest.fixture()
def later(monkeypatch):
    """clock.timestamp を進める（later(秒)）"""
    base = clock.timestamp()
    shift = {"s": 0.0}
    monkeypatch.setattr(clock, "timestamp", lambda: base + shift["s"])

    def go(sec):
        shift["s"] += sec
    return go


@pytest.fixture()
def gas(db, monkeypatch):
    crud.set_setting(db, "gas_url", URL)
    crud.set_setting(db, "gas_token", OLD)
    crud.set_setting(db, "gcal_enabled", True)
    db.commit()
    fake = FakeGas()
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    return fake


@pytest.fixture()
def unlocked(monkeypatch):
    """解除中（ノルマ・勉強目標を達成し、ゲームの時間帯の中）"""
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": True, "game_base": True, "goal_met": True,
                                                                   "game_window_open": True})


def _token(db):
    db.expire_all()
    return crud.get_setting(db, "gas_token")


def _pending(db):
    db.expire_all()
    return crud.get_setting(db, secret_keys.GAS_TOKEN_PENDING_KEY)


def _rotate(client, **kw):
    return client.post("/api/gcal/token_rotate", **kw)


# ---------- うまくいく ----------
def test_rotate_replaces_both_sides_without_showing_the_value(db, client, gas, unlocked):
    r = _rotate(client)
    assert r.status_code == 200, r.text
    new = _token(db)
    assert new != OLD and re.fullmatch(r"[A-Za-z0-9]{64}", new)
    assert gas.pc == new and gas.next is None             # Apps Script の TOKEN_PC も新しい値
    assert _pending(db) is None
    body = r.text
    assert new not in body and OLD not in body             # 返事に値を出さない
    assert r.json()["message"].startswith("新しくしました（")
    assert [c["action"] for c in gas.calls] == ["token_rotate", "token_confirm"]
    assert gas.calls[0]["token"] == OLD and gas.calls[1]["token"] == new
    # 古い値はもう通らない・新しい値で今までの口が動く
    assert gas._handle({"token": OLD, "action": "list_events"})["ok"] is False
    assert gcal_sync.pull_google_events(db)["ok"] is True
    st = client.get("/api/gcal/status").json()
    assert st["token_rotated"] and st["token_pending"] is False
    assert new not in json.dumps(st)


def test_new_tokens_are_random(db, client, gas, unlocked):
    seen = set()
    for _ in range(3):
        assert _rotate(client).status_code == 200
        seen.add(_token(db))
    assert len(seen) == 3


# ---------- 途中で通信が切れる ----------
def test_rotate_not_delivered_keeps_old(db, client, gas, unlocked, later):
    gas.fail["token_rotate"] = "before"
    r = _rotate(client)
    assert r.status_code == 502
    assert "今までのまま" in r.json()["detail"]
    assert _token(db) == OLD and gas.pc == OLD and gas.next is None
    # 確かめの1回の bad token だけでは途中の値を捨てない（点検の指摘1）
    assert _pending(db)["value"]
    assert gcal_sync.pull_google_events(db)["ok"] is True
    # 期限（10分）の前にもう一度押しても、新しい入れ替えを始めない（途中の値を上書きしない）
    r = _rotate(client)
    assert r.status_code == 409
    assert [c["action"] for c in gas.calls].count("token_rotate") == 1
    # 期限を過ぎ、2回目も Apps Script が知らなければ捨てて、新しく入れ替える
    later(gcal_sync.PENDING_DISCARD_SEC + 1)
    r = _rotate(client)
    assert r.status_code == 200, r.text
    assert _token(db) == gas.pc != OLD


def test_rotate_reply_lost_is_confirmed_by_check(db, client, gas, unlocked):
    gas.fail["token_rotate"] = "after"      # Apps Script は置いたが、返事が届かない
    r = _rotate(client)
    assert r.status_code == 200, r.text
    assert _token(db) == gas.pc != OLD


def test_confirm_reply_lost_then_background_call_recovers(db, client, gas, unlocked):
    gas.fail["token_confirm"] = "after"     # Apps Script は確定した（古い値は無効）が、返事が届かない
    r = _rotate(client)
    assert r.status_code == 502
    assert "自動でつながります" in r.json()["detail"]
    assert _token(db) == OLD and gas.pc != OLD
    assert _pending(db)                      # 新しい値は SQLite に残っている
    # 次の読み取り（5分ごとの裏の呼び出し）：古い値が断られたら、残っている新しい値で確かめて取り戻す
    assert gcal_sync.pull_google_events(db)["ok"] is True
    assert _token(db) == gas.pc
    assert _pending(db) is None


def test_confirm_not_delivered_then_next_press_finishes(db, client, gas, unlocked):
    gas.fail["token_confirm"] = "before"    # 確かめが届かない（Apps Script は新しい値を置いたまま）
    assert _rotate(client).status_code == 502
    assert _token(db) == OLD and gas.pc == OLD
    assert gcal_sync.pull_google_events(db)["ok"] is True   # その間も古い値でつながる
    r = _rotate(client)                                      # もう一度押す：前の途中を片づけて終える
    assert r.status_code == 200, r.text
    assert _token(db) == gas.pc != OLD
    assert _pending(db) is None


def test_check_fails_and_pending_expired(db, client, gas, unlocked, later):
    gas.fail["token_confirm"] = "before"
    assert _rotate(client).status_code == 502
    gas.next = None                          # 10分たって Apps Script が新しい値を捨てた
    assert gcal_sync.pull_google_events(db)["ok"] is True   # 古い値のまま
    later(gcal_sync.PENDING_DISCARD_SEC + 1)
    assert _rotate(client).status_code == 409   # 1回目の bad token：まだ捨てない
    later(1)
    r = _rotate(client)                         # 期限の後の2回目：捨てて新しく入れ替える
    assert r.status_code == 200, r.text
    assert _token(db) == gas.pc != OLD


def test_overlapping_confirms_do_not_lock_out(db, client, gas, unlocked):
    """確定が重なり、Apps Script は確定したのに本体には bad token が返った（点検の指摘1）：途中の値を残し、次の呼び出しで取り戻す"""
    gas.race_confirm = 1
    r = _rotate(client)
    assert r.status_code == 502
    assert gas.pc != OLD and _token(db) == OLD
    assert _pending(db)["value"] == gas.pc       # 捨てていない
    assert gcal_sync.pull_google_events(db)["ok"] is True   # 古い値が断られる → 途中の値で確かめて取り戻す
    assert _token(db) == gas.pc and _pending(db) is None


# ---------- 合言葉が合っていないとき（入れ違ったまま呼び続けて、スマホまで締め出さない） ----------
class _SameDb:
    """gcal_sync.SessionLocal の代わり（裏の呼び出しにもテストの db を使わせる）"""

    def __init__(self, db):
        self.db = db

    def __call__(self):
        return self

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


def test_mismatch_backs_off_and_tells(db, client, gas, later, monkeypatch):
    monkeypatch.setattr(gcal_sync, "SessionLocal", _SameDb(db))
    gas.pc = "changed-by-hand-on-apps-script"
    with pytest.raises(Exception):
        gcal_sync.pull_google_events(db)
    db.expire_all()
    st = crud.get_setting(db, "gcal_status")
    assert st["token_mismatch"] == gcal_sync.TOKEN_MISMATCH_TEXT
    assert "Apps Script の TOKEN_PC を入れ直してください" in st["token_mismatch"]
    n = len(gas.calls)
    # 裏の呼び出し（スマホの確認・5分ごとの読み取り）は間隔を大きく空ける（呼ばない）
    assert gcal_sync.phone_poll_once() is True
    gcal_sync._CalendarPoller()()
    assert len(gas.calls) == n
    later(gcal_sync.TOKEN_MISMATCH_BACKOFF_SEC + 1)
    gcal_sync.phone_poll_once()
    assert len(gas.calls) == n + 1               # 空けたあとは1回だけ試す
    # 本人が合言葉を入れ直したら、すぐに再開し、表示も消える
    crud.set_setting(db, "gas_token", gas.pc)
    db.commit()
    assert gcal_sync.pull_google_events(db)["ok"] is True
    db.expire_all()
    assert not crud.get_setting(db, "gcal_status").get("token_mismatch")
    assert not gcal_sync.token_backoff_active(crud.get_all_settings(db))


def test_unknown_result_blocks_new_rotation(db, client, gas, unlocked):
    gas.fail["token_confirm"] = "before"
    assert _rotate(client).status_code == 502
    gas.fail["token_confirm"] = "before"     # 前の途中を確かめる呼び出しも届かない
    r = _rotate(client)
    assert r.status_code == 502
    assert "前の入れ替え" in r.json()["detail"]
    assert [c["action"] for c in gas.calls].count("token_rotate") == 1   # 新しい入れ替えを始めない


# ---------- 二度押し・制限中・古い Apps Script・スマホ ----------
def test_double_press_while_running_is_refused(db, client, gas, unlocked):
    assert gcal_sync._ROTATE_LOCK.acquire(blocking=False)
    try:
        r = _rotate(client)
    finally:
        gcal_sync._ROTATE_LOCK.release()
    assert r.status_code == 409
    assert gas.calls == []


def test_refused_while_restricted(db, client, gas, monkeypatch):
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": False, "game_base": False})
    r = _rotate(client)
    assert r.status_code == 423
    assert "制限中は Google 連携の URL・合言葉を変更できません" in r.json()["detail"]
    assert gas.calls == [] and _token(db) == OLD


def test_old_apps_script(db, client, unlocked, monkeypatch):
    crud.set_setting(db, "gas_url", URL)
    crud.set_setting(db, "gas_token", OLD)
    db.commit()
    fake = FakeGas(old_version=True)
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    r = _rotate(client)
    assert r.status_code == 502
    assert "Apps Script が古いので入れ替えられません" in r.json()["detail"]
    assert _token(db) == OLD and _pending(db) is None


def test_not_from_phone(db, client, gas, unlocked):
    r = _rotate(client, headers=REMOTE)
    assert r.status_code == 403
    assert gas.calls == []


def test_cannot_set_url_or_value_through_rotate(db, client, gas, unlocked):
    r = _rotate(client, json={"gas_url": "https://script.google.com/macros/s/evil/exec", "token": "x" * 64,
                              "new_token": "y" * 64})
    assert r.status_code == 200
    assert crud.get_setting(db, "gas_url") == URL
    assert _token(db) not in ("x" * 64, "y" * 64)


def test_not_configured(db, client, unlocked, monkeypatch):
    monkeypatch.setattr(gcal_sync, "_post_gas", FakeGas())
    assert _rotate(client).status_code == 400


# ---------- 保存の守り ----------
def test_pending_value_is_secret_and_protected(db, client, gas, unlocked):
    gas.fail["token_confirm"] = "before"
    _rotate(client)
    pending = _pending(db)["value"]
    got = client.get("/api/settings").json()
    assert pending not in json.dumps(got)
    assert secret_keys.GAS_TOKEN_PENDING_KEY in secret_keys.SECRET_SETTING_KEYS
    for key, value in ((secret_keys.GAS_TOKEN_PENDING_KEY, {"value": "z" * 64, "at": "x"}),
                       (gcal_sync.TOKEN_ROTATED_KEY, "2000-01-01 00:00")):
        r = client.put("/api/settings", json={key: value})
        assert r.status_code == 423, key
