"""Apps Script が返す「PC の計測」（スマホ用ページの表示のため、PC が送った pc_timer をそのまま返すもの）を、
iPhone のタイマーとして覚えない（2026-11-27：小窓で止めたあとも、次の確認まで最長30秒、ホームの数字が「📱 …」として
動き続けていた。PC の習慣の計測を「スマホから始めた」と断る記録も残っていた）"""
import pytest

from app import clock, crud, gcal_sync, models, widget_api


@pytest.fixture()
def gas(db, monkeypatch):
    """作り物の Apps Script（gas_bridge.gs の phoneSync / timerState と同じ：スマホのタイマーが無ければ PC の計測を返す）"""
    box = {"phone": None, "source": True}

    def call(db_, url, body, key, label):
        pc = body.get("pc_timer") or {}
        if box["phone"] is not None:
            t = {"running": True, "source": "phone", **box["phone"]}
        elif pc.get("running"):
            t = {"running": True, "task": pc.get("task"), "started": pc.get("started")}
            if box["source"]:
                t["source"] = "pc"
        else:
            t = {"running": False}
        return {"ok": True, "timer": t, "inbox": [], "cmd": ""}
    monkeypatch.setattr(gcal_sync, "_gas_target", lambda settings, msg: ("https://script.google.com/x", "t"))
    monkeypatch.setattr(gcal_sync, "_call_gas", call)
    yield box
    gcal_sync._PHONE_TIMER.update({"running": False, "task": "", "started_ms": 0})


def _pc_running(task):
    started = int(clock.timestamp() * 1000) - 120_000
    return lambda: {"running": True, "task": task, "started": started, "source": "widget"}


@pytest.mark.parametrize("with_source", [True, False])
def test_pc_timer_echoed_back_is_not_a_phone_timer(db, gas, with_source):
    gas["source"] = with_source   # source の無い古い Apps Script でも（始めた時刻が同じなら PC のもの）
    r = gcal_sync.phone_sync_once(db, _pc_running("数学"), lambda: "")
    assert r["timer"]["running"] is False and gcal_sync.phone_timer_state()["running"] is False
    # 小窓が止まった直後の status に「📱 数学」が出ない
    widget_api.widget.last_ping = clock.timestamp()
    st = widget_api.widget_status()
    assert st["running"] is False and st["source"] == ""


def test_pc_habit_timer_is_not_refused_as_phone(db, gas, today):
    db.add(models.TodoItem(kind="habit", title="英語", weekdays=str(clock.today().weekday()), start="10:00",
                           end="11:00", enabled=True, created=""))
    db.commit()
    gcal_sync.phone_sync_once(db, _pc_running("英語"), lambda: "")
    assert "phone_refused" not in (crud.get_setting(db, "gcal_status") or {})


def test_real_phone_timer_is_still_shown(db, gas):
    gas["phone"] = {"task": "単語", "started": int(clock.timestamp() * 1000) - 30_000}
    r = gcal_sync.phone_sync_once(db, _pc_running("数学"), lambda: "")
    assert r["timer"]["running"] is True and r["timer"]["task"] == "単語"
