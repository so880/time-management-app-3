"""スプレッドシート連携 第2段階（2026-12-03）：読む・書く・計測との結び付き・画面の形。
計画の「5. 起こりうること」の33通りを、作りものの Apps Script（sheet_fake.FakeGas）で確かめる（番号は計画の表の番号）。
本物の Google・本物の DB には触れない。
"""
from datetime import datetime, timedelta

import pytest

from app import clock, config, crud, gcal_sync, http_json, models, sessions, sheet_sync, widget_state
from app.services import gate, sheet_cache, sheet_time, sheet_view

from .sheet_fake import TOKEN, FakeGas

NOON = datetime(2026, 12, 3, 12, 0)
TODAY = "2026-12-03"


@pytest.fixture()
def gas(db, monkeypatch, tmp_path, at_time):
    """Google 連携オン・作りものの Apps Script・写しは一時フォルダ・時刻は 2026-12-03 12:00"""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    gcal_sync.reset_token_mismatch()
    widget_state.remember_sheet_pick("", "")
    at_time(NOON)
    crud.set_setting(db, "gcal_enabled", True)
    crud.set_setting(db, "gas_url", "https://script.google.com/macros/s/x/exec")
    crud.set_setting(db, "gas_token", TOKEN)
    db.commit()
    fake = FakeGas(TODAY)
    monkeypatch.setattr(gcal_sync, "_post_gas", fake)
    yield fake
    gcal_sync.reset_token_mismatch()


def _later(at_time, sec):
    return at_time(NOON + timedelta(seconds=sec))


def _record(db, content="レポート", minutes=30, end=None, **kw):
    end_ts = (end or NOON).timestamp()
    rec = sessions.record_session(db, category=kw.pop("category", "勉強"), content=content, minutes=minutes,
                                  end_ts=end_ts, now=end or NOON, **kw)
    db.commit()
    return rec


def _rows(db):
    return db.query(models.SheetTaskTime).order_by(models.SheetTaskTime.id).all()


def _loop(db):
    """裏のループの1回分（画面の書き込みは送信待ちに入れてすぐ返り、送るのはここ：sheet_sync.kick で起こされる）"""
    sheet_sync.step(db)
    db.expire_all()


def _outbox_states(db):
    db.expire_all()
    return [o["state"] for o in crud.get_setting(db, sheet_cache.OUTBOX_KEY) or []]


# ---------- 読む ----------
def test_refresh_saves_cache_and_day_and_view(db, gas):
    gas.task("T001", "レポート", today_min=None, reasons=["締切が今日"], due=TODAY)
    gas.task("T002", "ES提出", today_min=150, reasons=["必要時間が上限超え"])
    gas.task("T003", "買い出し", tier=2)
    gas.task("T004", "設計メモ", tier=3)
    st = sheet_sync.refresh(db, force=True)
    assert st["state"] == "ok" and st["gas_version"] == "2026-12-03b"
    v = sheet_view.view(db)
    assert v["state"] == "ok" and v["can_write"] is True
    assert [t["id"] for t in v["today_tasks"]] == ["T001", "T002"]
    assert v["today_tasks"][1]["today_min"] == 150 and v["today_tasks"][0]["urgent"] is True
    assert [t["id"] for t in v["tier2"]] == ["T003"] and [t["id"] for t in v["tier3"]] == ["T004"]
    assert v["day_stale"] is False and v["cap_min"] == 90
    # 合言葉は写しに入らない
    assert TOKEN not in sheet_cache.cache_path().read_text(encoding="utf-8")


def test_refresh_throttle_30s_and_loop_interval(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    n = len(gas.calls)
    sheet_sync.refresh(db, force=True)                 # 30秒以内は読まない
    _later(at_time, 20)
    sheet_sync.refresh(db)                             # 裏のループ：5分たっていなければ読まない
    assert len(gas.calls) == n
    _later(at_time, sheet_sync.REFRESH_SEC + 1)
    sheet_sync.refresh(db)
    assert len(gas.calls) == n + 1


def test_1_offline_read_keeps_last_cache_and_backs_off(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.mode = "offline"
    _later(at_time, 400)
    st = sheet_sync.refresh(db)
    assert st["state"] == "error" and "通信" in st["error"]
    assert st["next_ts"] == pytest.approx(NOON.timestamp() + 400 + 60)
    v = sheet_view.view(db)
    assert v["state"] == "error" and "前の内容" in v["message"] and [t["id"] for t in v["today_tasks"]] == ["T001"]
    _later(at_time, 1200)
    v = sheet_view.view(db)
    assert v["age_min"] == 20


def test_5_quota_waits_30min(db, gas, at_time):
    gas.mode = "quota"
    st = sheet_sync.refresh(db, force=True)
    assert st["state"] == "error" and "30分後" in st["error"]
    assert st["next_ts"] == pytest.approx(NOON.timestamp() + 1800)


def test_6_token_mismatch_stops_calls(db, gas, at_time):
    crud.set_setting(db, "gas_token", "wrong")
    db.commit()
    st = sheet_sync.refresh(db, force=True)
    assert st["state"] == "token"
    n = len(gas.calls)
    _later(at_time, 600)
    sheet_sync.refresh(db, force=True)       # 30分あける仕組み（token_backoff_active）に乗る
    sheet_sync.flush(db)
    assert len(gas.calls) == n
    assert sheet_view.view(db)["can_write"] is False


def test_7_old_gas_message_names_versions_and_refuses_writes(db, gas):
    gas.mode = "old"
    gcal_sync.phone_sync_once(db)            # phone_sync は通る（版 2026-12-01a を覚える）
    st = sheet_sync.refresh(db, force=True)
    assert st["state"] == "old_gas"
    assert "2026-12-03b 以上が必要" in st["error"] and "いまは 2026-12-01a" in st["error"]
    v = sheet_view.view(db)
    assert v["state"] == "old_gas" and v["can_write"] is False
    with pytest.raises(Exception) as e:
        sheet_sync.complete(db, "T001", 10)
    assert getattr(e.value, "status_code", 0) == 409


def test_8_phone_token_message(db, gas):
    gas.mode = "phone_token"
    with pytest.raises(Exception):
        gcal_sync.phone_sync_once(db)
    st = sheet_sync.refresh(db, force=True)
    assert st["state"] == "old_gas" and st["error"] == gcal_sync.NOT_PC_TOKEN_TEXT
    assert "PC 用ではありません" in crud.get_setting(db, "gcal_status")["phone_error"]


def test_9_not_set_and_off(db, gas):
    gas.mode = "not_set"
    assert sheet_sync.refresh(db, force=True)["state"] == "not_set"
    assert sheet_view.view(db)["state"] == "not_set"
    crud.set_setting(db, "gcal_enabled", False)
    db.commit()
    n = len(gas.calls)
    sheet_sync.refresh(db, force=True)
    assert len(gas.calls) == n and sheet_view.view(db)["state"] == "off"


def test_10_headers_changed_keeps_cache_and_message(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.mode = "headers"
    _later(at_time, 60)
    st = sheet_sync.refresh(db, force=True)
    assert st["state"] == "error" and "目安(分)" in st["error"]
    assert [t["id"] for t in sheet_view.view(db)["today_tasks"]] == ["T001"]


def test_26_broken_cache_file_reads_again(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    sheet_cache.cache_path().write_text("{broken", encoding="utf-8")
    assert sheet_cache.load_cache() is None
    v = sheet_view.view(db)
    assert v["state"] == "loading" and v["tier2"] == []
    _later(at_time, 60)
    sheet_sync.refresh(db, force=True)
    assert sheet_cache.load_cache() is not None


# ---------- その日の写し ----------
def test_29_today_min_is_max_of_morning_and_now_and_tier_kept(db, gas, at_time):
    t = gas.task("T002", "ES提出", today_min=150, reasons=["必要時間が上限超え"])
    sheet_sync.refresh(db, force=True)
    t["today_min"] = 100                    # やった時間を足して必要時間が減った → その日は朝の値のまま
    _later(at_time, 60)
    sheet_sync.refresh(db, force=True)
    assert sheet_view.view(db)["today_tasks"][0]["today_min"] == 150
    t["tier"], t["today_min"], t["reasons"] = 2, None, []   # 上限を下回って2段目になっても、その日は1段目に残す
    _later(at_time, 120)
    sheet_sync.refresh(db, force=True)
    assert [x["id"] for x in sheet_view.view(db)["today_tasks"]] == ["T002"]
    t["tier"], t["today_min"], t["reasons"] = 1, 200, ["必要時間が上限超え"]   # 厳しくなる変更はすぐ
    _later(at_time, 180)
    sheet_sync.refresh(db, force=True)
    assert sheet_view.view(db)["today_tasks"][0]["today_min"] == 200
    gas.task("T009", "あとから入った", today_min=None)    # あとから1段目に入った行は足す
    _later(at_time, 240)
    sheet_sync.refresh(db, force=True)
    assert [x["id"] for x in sheet_view.view(db)["today_tasks"]] == ["T002", "T009"]


def test_14_deleted_row_leaves_day_and_time_stays_local(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.tasks.clear()                       # 人がシートで行を消した（完了のタブへ移した）
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "not_found"
    _later(at_time, 60)
    sheet_sync.refresh(db, force=True)
    rows = sheet_view.view(db)["today_tasks"]
    assert [(r["id"], r["missing"]) for r in rows] == [("T001", True)]   # 1回見えないだけでは外さない
    for sec in (600, 1000):
        _later(at_time, sec)
        sheet_sync.refresh(db, force=True)
    assert sheet_view.view(db)["today_tasks"] == []    # 続けて3回・15分見えない → 外す
    assert sheet_time.history(db, "T001")["credited"] == 30


def test_29b_row_missing_once_does_not_reenter_with_smaller_today_min(db, gas, at_time):
    """点検 6：1回の読み取りで行が見えなくても、その日は朝の値を覚えておき、戻ったときに小さい値で入り直さない"""
    gas.task("T002", "ES提出", today_min=150, reasons=["必要時間が上限超え"])
    sheet_sync.refresh(db, force=True)
    saved = list(gas.tasks)
    gas.tasks.clear()                       # 人の並べ替えの途中・一時的に空で返った
    _later(at_time, 60)
    sheet_sync.refresh(db, force=True)
    gas.tasks.extend(saved)
    gas.tasks[0]["today_min"] = 60          # やった分だけ小さくなった値で戻る
    _later(at_time, 120)
    sheet_sync.refresh(db, force=True)
    assert sheet_view.view(db)["today_tasks"][0]["today_min"] == 150
    # しばらく見えずに外れても、値は覚えていて、戻れば max で入り直す
    gas.tasks.clear()
    for sec in (200, 800, 1300):
        _later(at_time, sec)
        sheet_sync.refresh(db, force=True)
    assert sheet_view.view(db)["today_tasks"] == []
    assert sheet_time.resolve(db, "ES提出") is None          # 外れている間は名前の一致にも使わない
    gas.tasks.extend(saved)
    gas.tasks[0]["today_min"] = 40
    _later(at_time, 1400)
    sheet_sync.refresh(db, force=True)
    rows = sheet_view.view(db)["today_tasks"]
    assert [(r["id"], r["today_min"]) for r in rows] == [("T002", 150)]


def test_20_21_new_day_offline_and_date_mismatch(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    # 0時をまたいで通信が切れている → 昨日の内容（day_stale）
    at_time(datetime(2026, 12, 4, 0, 30))
    gas.mode = "offline"
    sheet_sync.refresh(db)
    v = sheet_view.view(db)
    assert v["day_stale"] is True and [t["id"] for t in v["today_tasks"]] == ["T001"]
    # PC は 12/4 だが Apps Script はまだ 12/3（0時の前後）：Apps Script の日付でその日の写しを決める
    gas.mode = ""
    at_time(datetime(2026, 12, 4, 0, 40))
    sheet_sync.refresh(db, force=True)
    assert crud.get_setting(db, sheet_cache.DAY_KEY)["date"] == TODAY
    assert sheet_view.view(db)["day_stale"] is True
    gas.today = "2026-12-04"
    at_time(datetime(2026, 12, 4, 0, 45))
    sheet_sync.refresh(db, force=True)
    assert sheet_view.view(db)["day_stale"] is False
    # 古い日付の返事では戻さない
    gas.today = TODAY
    at_time(datetime(2026, 12, 4, 0, 50))
    sheet_sync.refresh(db, force=True)
    assert crud.get_setting(db, sheet_cache.DAY_KEY)["date"] == "2026-12-04"


def test_12_duplicate_id_marked_and_write_waits_15min(db, gas, at_time):
    gas.task("T004", "設計メモ")
    gas.task("T004", "コピーした行")
    sheet_sync.refresh(db, force=True)
    assert sheet_view.view(db)["dup_ids"] == ["T004"]
    _record(db, content="設計メモ", sheet_task_id="T004")
    sheet_sync.flush(db)
    row = _rows(db)[0]
    assert row.state == "pending" and row.error.startswith("duplicate id")
    n = len(gas.calls)
    _later(at_time, 600)
    sheet_sync.flush(db)
    assert len(gas.calls) == n                  # 15分はあける
    gas.tasks.pop()                             # 写しが番号を振り直した
    _later(at_time, 901)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent"


# ---------- 時間を送る ----------
def test_link_by_id_sends_credited_minutes_once(db, gas):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=40, sheet_task_id="T001", started_via="sheet_row")
    row = _rows(db)[0]
    assert (row.task_id, row.task_name, row.minutes, row.credited, row.started_via, row.state) == \
        ("T001", "レポート", 40, 40, "sheet_row", "pending")
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent" and gas.tasks[0]["done_min"] == 40
    call = [c for c in gas.calls if c["action"] == "task_add_minutes"][0]
    assert call["expect_name"] == "レポート" and call["minutes"] == 40 and call["req_id"] == row.req_id
    sheet_sync.flush(db)
    assert gas.tasks[0]["done_min"] == 40


def test_decision4_sends_credited_not_measured(db, gas, monkeypatch):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    monkeypatch.setattr(sessions.presence, "credited_parts", lambda db, parts, iv: [25 for _ in parts])
    _record(db, minutes=40, sheet_task_id="T001")
    sheet_sync.flush(db)
    assert gas.tasks[0]["done_min"] == 25
    v = sheet_view.view(db)["today_tasks"][0]
    assert (v["measured_today"], v["credited_today"]) == (40, 25)   # 画面には計測した分も並べる


def test_name_match_only_unique_today_tier1(db, gas):
    gas.task("T001", "レポート")
    gas.task("T002", "数学")
    gas.task("T003", "数学")
    gas.task("T004", "英語", tier=2)
    sheet_sync.refresh(db, force=True)
    _record(db, content="レポート")
    _record(db, content="数学")             # 同じ名前が2つ → 結び付けない
    _record(db, content="英語")             # 2段目 → 結び付けない
    assert [(r.task_id, r.started_via) for r in _rows(db)] == [("T001", "name_match")]


def test_widget_start_pick_links_by_id(db, gas, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    widget_state.remember_sheet_pick("別名の作業", "T001")
    sheet_id, via = widget_state.take_sheet_pick("別名の作業")
    assert (sheet_id, via) == ("T001", "sheet_row")
    assert widget_state.take_sheet_pick("別名の作業") == ("", "")   # 1回だけ


def test_1_offline_write_backoff_steps(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode = "offline"
    sheet_sync.flush(db)
    row = _rows(db)[0]
    assert (row.state, row.tries) == ("pending", 1)
    n = len(gas.calls)
    _later(at_time, 30)
    sheet_sync.flush(db)
    assert len(gas.calls) == n               # 1分あける
    _later(at_time, 61)
    sheet_sync.flush(db)
    assert _rows(db)[0].tries == 2
    _later(at_time, 61 + 100)
    sheet_sync.flush(db)
    assert _rows(db)[0].tries == 2           # 2回目のあとは2分
    gas.mode = ""
    _later(at_time, 61 + 121)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent" and gas.tasks[0]["done_min"] == 30


def test_2_lost_reply_is_not_added_twice(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode, gas.mode_once = "lose_reply", True
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "pending" and gas.tasks[0]["done_min"] == 30   # 足されたが返事が消えた
    _later(at_time, 61)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent" and gas.tasks[0]["done_min"] == 30      # 同じ req_id → duplicate


def test_3_after_5h_unknown_and_answers(db, gas, at_time, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode = "offline"
    sheet_sync.flush(db)
    _later(at_time, 5 * 3600 + 1)
    sheet_sync.flush(db)
    row = _rows(db)[0]
    assert row.state == "unknown"
    need = sheet_view.view(db)["need_answer"]
    assert [(n["kind"], n["state"], n["id"]) for n in need] == [("time", "unknown", "T001")]
    gas.mode = ""
    n = len(gas.calls)
    _later(at_time, 6 * 3600)
    sheet_sync.flush(db)
    assert len(gas.calls) == n               # 自動では送らない
    old_req = row.req_id
    assert client.post("/api/sheet/resolve", json={"kind": "time", "key": str(row.id), "answer": "resend"}).json()["ok"]
    db.expire_all()
    assert _rows(db)[0].state == "pending" and _rows(db)[0].req_id != old_req
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent"


def test_2b_pc_off_6h_after_lost_reply_does_not_resend(db, gas, at_time):
    """点検 2：時間を送った返事が消えた → PC を切って6時間あとに起動。Apps Script は番号を忘れているので、送らずに unknown"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode, gas.mode_once = "lose_reply", True
    sheet_sync.flush(db)
    assert gas.tasks[0]["done_min"] == 30
    _later(at_time, 6 * 3600 + 60)
    gas.reqs.clear()                          # 6時間たって Apps Script が番号を忘れた
    n = len(gas.calls)
    sheet_sync.flush(db)
    assert [c["action"] for c in gas.calls[n:]] == []           # 送らない
    assert _rows(db)[0].state == "unknown" and gas.tasks[0]["done_min"] == 30   # 2回足されない


def test_2c_refused_then_6h_is_failed_not_resent(db, gas, at_time):
    """断られていた（足せていない）ものは、6時間あとに送らずに failed（もう一度送るかを本人が決める）"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode = "busy"
    sheet_sync.flush(db)
    gas.mode = ""
    _later(at_time, 6 * 3600)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "failed" and gas.adds() == 0


def test_2d_never_sent_rows_are_sent_even_if_created_long_ago(db, gas, at_time):
    """一度も送っていない（作ったあと PC を切った）ものは、6時間あとでも送る（二重の心配がない）"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    _later(at_time, 7 * 3600)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent" and gas.tasks[0]["done_min"] == 30


def test_2e_old_gas_or_token_attempts_do_not_count_as_sent(db, gas, at_time):
    """古い Apps Script・合言葉違いで届かなかった回は「送った」に数えない（5時間はつながって最初に送った時から）"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode = "phone_token"                  # unknown action（実行されていない）
    sheet_sync.flush(db)
    assert _rows(db)[0].tries == 0
    gas.mode = ""
    _later(at_time, 6 * 3600)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent"


@pytest.mark.parametrize("action", ["memo", "complete", "pending_clear"])
def test_2f_outbox_pc_off_6h_after_lost_reply_is_unknown(db, gas, client, at_time, action):
    """点検 2：思考メモ・完了・保留の取り消しも、返事が消えて6時間あとなら送らずに unknown（2つにならない）"""
    gas.task("T001", "レポート")
    gas.pending.append({"id": "T001", "name": "レポート", "at": "2026-12-03 08:00"})
    sheet_sync.refresh(db, force=True)
    gas.mode, gas.mode_once = "lose_reply", True
    if action == "memo":
        client.post("/api/sheet/memo", json={"text": "考えたこと"})
    elif action == "complete":
        client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5})
    else:
        client.post("/api/sheet/pending_clear", json={"id": "T001"})
    _loop(db)                                   # 裏のループが送った（返事が消えた）
    _later(at_time, 6 * 3600 + 60)
    gas.reqs.clear()
    n = len(gas.calls)
    sheet_sync.flush(db)
    assert [c for c in gas.calls[n:] if c.get("action") != "sheet_app_view"] == []
    items = crud.get_setting(db, sheet_cache.OUTBOX_KEY)
    assert [o["state"] for o in items] == ["unknown"]
    assert len(gas.memos) == (1 if action == "memo" else 0)
    assert [n_["state"] for n_ in sheet_view.view(db)["need_answer"]] == ["unknown"]


def test_4_11_busy_and_row_moved_retry_after_1min(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode = "busy"
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "pending"
    gas.mode = "row_moved"
    _later(at_time, 61)
    sheet_sync.flush(db)
    assert (_rows(db)[0].state, _rows(db)[0].tries) == ("pending", 2)
    gas.mode = ""
    _later(at_time, 61 + 30)
    sheet_sync.flush(db)
    assert _rows(db)[0].tries == 2               # 1分はあける
    _later(at_time, 61 + 61)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent"


def test_5_quota_write_waits_30min(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    gas.mode = "quota"
    sheet_sync.flush(db)
    gas.mode = ""
    _later(at_time, 600)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "pending"
    _later(at_time, 1801)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "sent"


def test_13_renamed_task_mismatch_and_answer(db, gas, client):
    gas.task("T040", "A")
    sheet_sync.refresh(db, force=True)
    _record(db, content="A", sheet_task_id="T040")
    gas.tasks[0]["name"] = "B"                # ID の使い回し・名前の変更
    sheet_sync.flush(db)
    row = _rows(db)[0]
    assert row.state == "mismatch" and "「A」から「B」" in row.error and gas.tasks[0]["done_min"] == 0
    r = client.post("/api/sheet/resolve", json={"kind": "time", "key": str(row.id), "answer": "resend"})
    assert r.status_code == 200
    sheet_sync.flush(db)
    db.expire_all()
    assert _rows(db)[0].state == "sent" and gas.tasks[0]["done_min"] == 30
    assert "expect_name" not in [c for c in gas.calls if c["action"] == "task_add_minutes"][-1]


def test_19_midnight_split_makes_two_rows(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    end = datetime(2026, 12, 4, 0, 20)
    at_time(end)
    gas.today = "2026-12-04"
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=50, end=end, sheet_task_id="T001")
    rows = _rows(db)
    assert sorted((r.date, r.minutes) for r in rows) == [("2026-12-03", 30), ("2026-12-04", 20)]
    v = sheet_view.view(db)["today_tasks"][0]
    assert v["measured_today"] == 20             # 今日の分は今日の0時以降だけ


def test_22_task_completed_during_measurement(db, gas):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.tasks.clear()
    _record(db, sheet_task_id="T001")
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "not_found"


def test_23_autotimer_record_not_linked_then_manual_link(db, gas, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    rec = _record(db, content="レポート", sheet_link=False)
    assert _rows(db) == []
    r = client.post("/api/sheet/link", json={"log_id": rec.logs[0].id, "task_id": "t001"})
    assert r.status_code == 200
    db.expire_all()
    assert [(x.task_id, x.started_via) for x in _rows(db)] == [("T001", "manual")]
    assert client.post("/api/sheet/link", json={"log_id": rec.logs[0].id, "task_id": "T001"}).status_code == 422


def test_23_linkable_lists_unlinked_pc_study_logs_of_today_and_yesterday(db, gas, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    free = _record(db, content="自動の計測", sheet_link=False)
    _record(db, content="レポート", end=NOON - timedelta(hours=1), sheet_task_id="T001")   # 付いている
    _record(db, content="昔の記録", end=NOON - timedelta(days=3), sheet_link=False)        # 古い
    _record(db, content="📱 スマホ", habit=False, bgm=sessions.PHONE_BGM)                 # スマホ
    db.commit()
    logs = client.get("/api/sheet/linkable").json()["logs"]
    assert [x["log_id"] for x in logs] == [free.logs[0].id]
    assert logs[0]["content"] == "自動の計測" and logs[0]["credited"] == logs[0]["minutes"]


def test_23_link_only_today_and_yesterday(db, gas, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    old = _record(db, content="昔の記録", end=NOON - timedelta(days=3), sheet_link=False)
    r = client.post("/api/sheet/link", json={"log_id": old.logs[0].id, "task_id": "T001"})
    assert r.status_code == 422 and "今日と昨日" in r.json()["detail"]


def test_24_phone_records_not_linked(db, gas):
    gas.task("T001", "📱 レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, content="📱 レポート", habit=False, bgm=sessions.PHONE_BGM, sheet_task_id="T001")
    assert _rows(db) == []


def test_25_restart_mid_send_resends_same_req(db, gas, at_time):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001")
    req = _rows(db)[0].req_id
    gas.mode, gas.mode_once = "lose_reply", True   # 送った直後に本体が止まった（返事を受け取れない）のと同じ
    sheet_sync.flush(db)
    db.expire_all()
    assert _rows(db)[0].req_id == req and _rows(db)[0].state == "pending"
    _later(at_time, 61)
    sheet_sync.flush(db)
    assert gas.tasks[0]["done_min"] == 30


# ---------- 完了・保留・思考メモ ----------
def test_sent_time_rereads_and_preview_counts_minutes_sent_after_read(db, gas, at_time):
    """時間を足したら読み直す（写しのやった時間を新しくする）。読み直す前でも、完了の実際(分)の初期値は足した分を含む"""
    gas.task("T001", "レポート", done_min=100)
    _later(at_time, 0)
    sheet_sync.refresh(db, force=True)
    _record(db, sheet_task_id="T001", minutes=30)
    _later(at_time, 60)
    assert sheet_sync.flush(db) is True        # 送った（まだ読み直していない）。足せたので True
    assert gas.tasks[0]["done_min"] == 130
    pre = sheet_sync.complete_preview(db, "T001")
    assert pre["done_min"] == 100 and pre["minutes"] == 130   # 写しは古いが、足した分を含める
    _later(at_time, 90)
    sheet_sync.refresh(db, after_write=True)   # 裏のループ（tick）：足せた（flush が True）ので読み直す
    pre = sheet_sync.complete_preview(db, "T001")
    assert pre["done_min"] == 130 and pre["minutes"] == 130   # 二重に足さない


def test_complete_flow_moves_row_and_marks_done(db, gas, client):
    gas.task("T001", "レポート", done_min=20)
    sheet_sync.refresh(db, force=True)
    pre = client.get("/api/sheet/complete_preview/T001").json()
    assert pre["minutes"] == 20
    n = len(gas.calls)
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 25, "review": "よくできた"}).json()
    assert r["ok"] and r["queued"] and r["sent"] is False
    assert gas.calls[n:] == []                 # 押したときは Apps Script を待たない（送信待ちに入れてすぐ返る）
    v = client.get("/api/sheet/view").json()
    assert v["today_tasks"][0]["done"] is True and v["today_tasks"][0]["sending"] is True
    assert v["completes_pending"] == 1
    _loop(db)
    assert client.get("/api/sheet/view").json()["completes_pending"] == 0
    assert gas.done == [{"id": "T001", "minutes": 25, "review": "よくできた"}]
    assert [c for c in gas.calls if c["action"] == "task_complete"][0]["expect_name"] == "レポート"
    v = client.get("/api/sheet/view").json()
    assert [t["id"] for t in v["today_tasks"]] == ["T001"] and v["today_tasks"][0]["done"] is True
    assert v["min_gas_version"] == gcal_sync.SHEET_MIN_GAS_VERSION


def test_complete_row_stays_done_while_waiting_to_send(db, gas, client, at_time):
    """2026-12-04：押したらすぐ「済み」。送る前・送っている間に読み直し（30秒ごと・画面から）が来ても行は戻らない（ちらつかない）"""
    gas.task("T001", "レポート", done_min=20)
    gas.task("T002", "ES提出")
    sheet_sync.refresh(db, force=True)
    gas.mode = "offline"                       # 送れない間
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 20}).json()
    assert r["queued"] is True

    def t1():
        return next(t for t in client.get("/api/sheet/view").json()["today_tasks"] if t["id"] == "T001")
    assert t1()["done"] is True and t1()["sending"] is True
    _later(at_time, 40)
    _loop(db)                                  # 送れない（通信）。読み直しも失敗
    assert t1()["done"] is True and t1()["sending"] is True
    gas.mode = ""
    _later(at_time, 80)
    sheet_sync.refresh(db, force=True)         # 送る前に読み直した：シートにはまだ T001 がある
    assert [t["id"] for t in gas.tasks] == ["T001", "T002"]
    assert t1()["done"] is True and t1()["sending"] is True
    _later(at_time, 140)
    _loop(db)                                  # やり直しの間隔（1分）がきた：送れた → 読み直し（T001 はシートに無い）
    assert gas.done[0]["id"] == "T001" and [t["id"] for t in gas.tasks] == ["T002"]
    assert t1()["done"] is True and t1()["sending"] is False
    for i in range(1, 5):                      # 続けて見えなくても（hidden になっても）済みのまま出す
        _later(at_time, 140 + 400 * i)
        sheet_sync.refresh(db, force=True)
        assert t1()["done"] is True


def test_kick_wakes_the_loop_without_waiting():
    """送信待ちを足したら、裏のループは TICK_SEC を待たずに動く（kick）"""
    import time
    sheet_sync.kick()
    t0 = time.monotonic()
    sheet_sync._sleep_or_wake(5)
    assert time.monotonic() - t0 < 1
    assert not sheet_sync._WAKE.is_set()       # 起こしたら印を消す（次は TICK_SEC 待つ）


def test_memo_and_pending_clear_do_not_wait_for_apps_script(db, gas, client):
    gas.task("T001", "レポート")
    gas.pending.append({"id": "T001", "name": "レポート", "at": "2026-12-03 08:00"})
    sheet_sync.refresh(db, force=True)
    n = len(gas.calls)
    assert client.post("/api/sheet/memo", json={"text": "考えたこと"}).json()["queued"] is True
    assert client.post("/api/sheet/pending_clear", json={"id": "T001"}).json()["queued"] is True
    assert gas.calls[n:] == []
    _loop(db)
    assert gas.memos == ["考えたこと"] and gas.pending == [] and _outbox_states(db) == []


def _blocking(gas, monkeypatch, action):
    """作りものの Apps Script の action を、gate が開くまで止める（通信が長くかかっている間を作る）"""
    import threading
    entered, gate = threading.Event(), threading.Event()

    def slow(url, payload, timeout=60):
        if payload.get("action") == action:
            entered.set()
            assert gate.wait(10)
        return gas(url, payload, timeout)
    monkeypatch.setattr(gcal_sync, "_post_gas", slow)
    return entered, gate


def _second_session(db):
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=db.get_bind(), autoflush=False)()


def test_complete_does_not_wait_for_a_slow_read(db, gas, client, monkeypatch):
    """2026-12-04：裏で写しを読んでいる（通信が長い）間でも、完了は待たずに送信待ちに積める。読み終わっても積んだ完了は消えない"""
    import threading
    import time
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    entered, gate = _blocking(gas, monkeypatch, "sheet_app_view")
    other = _second_session(db)
    th = threading.Thread(target=lambda: sheet_sync.refresh(other, after_write=True))
    th.start()
    try:
        assert entered.wait(5)
        t0 = time.monotonic()
        r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5}).json()
        pre = client.get("/api/sheet/complete_preview/T001").json()
        assert time.monotonic() - t0 < 2 and r["queued"] is True and pre["id"] == "T001"
    finally:
        gate.set()
        th.join(10)
        other.close()
    assert _outbox_states(db) == ["pending"]
    assert sheet_view.view(db)["today_tasks"][0]["done"] is True


def test_sending_outbox_keeps_items_added_meanwhile(db, gas, client, monkeypatch):
    """送信待ちを送っている間（通信中）に足された完了を、送り終えたときに消さない"""
    import threading
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    client.post("/api/sheet/memo", json={"text": "考えたこと"})
    entered, gate = _blocking(gas, monkeypatch, "memo_add")
    other = _second_session(db)
    th = threading.Thread(target=lambda: sheet_sync.flush(other))
    th.start()
    try:
        assert entered.wait(5)
        assert client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5}).json()["queued"] is True
    finally:
        gate.set()
        th.join(10)
        other.close()
    db.expire_all()
    items = crud.get_setting(db, sheet_cache.OUTBOX_KEY)
    assert gas.memos == ["考えたこと"] and [o["action"] for o in items] == ["task_complete"]


def test_queued_complete_waits_for_time_still_being_sent(db, gas, client, at_time):
    """送信待ちの完了は、そのやることに送る途中の時間がある間は送らない（完了は時間を先に送ってから：点検 3）"""
    gas.task("T001", "レポート", done_min=10)
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=30, sheet_task_id="T001")
    gas.mode = "offline"
    sheet_sync.flush(db)                                     # 時間は送る途中（tries=1）
    sheet_sync._enqueue(db, "task_complete", "T001", "レポート", {"id": "T001", "minutes": 40})
    gas.mode = ""
    _later(at_time, 10)
    sheet_sync.flush(db)                                     # 時間のやり直しはまだ（1分）→ 完了も送らない
    assert gas.done == [] and _outbox_states(db) == ["pending"]
    _later(at_time, 70)
    sheet_sync.flush(db)                                     # 時間が先、続けて完了
    assert gas.tasks == [] and gas.done[0]["minutes"] == 40 and _outbox_states(db) == []


def test_complete_does_not_merge_a_row_being_sent(db, gas, client):
    """いま裏で送っている（一度も送っていない）行は merged にしない。その行を送り終えるまで完了も送らない"""
    gas.task("T001", "レポート", done_min=10)
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=30, sheet_task_id="T001")
    rid = _rows(db)[0].id
    sheet_sync._POSTING[rid] = "T001"
    try:
        assert client.post("/api/sheet/complete", json={"id": "T001", "minutes": 40}).json()["queued"] is True
        db.expire_all()
        assert _rows(db)[0].state == "pending"
        sheet_sync._send_outbox(db, clock.timestamp())
        assert gas.done == []                                # 送っている行があるので、完了はまだ
    finally:
        sheet_sync._POSTING.pop(rid, None)
    _loop(db)
    assert gas.done[0]["minutes"] == 40 and _rows(db)[0].state == "sent"


def test_resolve_outbox_only_when_an_answer_is_needed(db, gas, client):
    """送っている最中・順番を待っている（pending）送信待ちには答えられない（409）。答えが要るものだけ受け付ける"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.mode = "offline"
    client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5})
    req = crud.get_setting(db, sheet_cache.OUTBOX_KEY)[0]["req_id"]
    for answer in ("resend", "drop"):
        r = client.post("/api/sheet/resolve", json={"kind": "outbox", "key": req, "answer": answer})
        assert r.status_code == 409
    assert _outbox_states(db) == ["pending"]
    gas.mode = ""
    gas.tasks[0]["name"] = "別のレポート"
    sheet_sync.flush(db, now_ts=clock.timestamp() + 3600)
    assert _outbox_states(db) == ["mismatch"]
    assert client.post("/api/sheet/resolve", json={"kind": "outbox", "key": req, "answer": "drop"}).json()["ok"] is True


def test_flush_takes_the_time_for_each_item(db, gas, client, monkeypatch, at_time):
    """5時間の判定・last_try の時刻は、flush の最初ではなく項目ごとに取り直す（前の項目の通信が長くても古い時刻を使わない）"""
    client.post("/api/sheet/memo", json={"text": "一つめ"})
    client.post("/api/sheet/memo", json={"text": "二つめ"})
    later = NOON + timedelta(seconds=30)

    def slow(url, payload, timeout=60):
        if payload.get("text") == "一つめ":
            at_time(later)                                 # 1つめの通信の間に30秒たった
        raise http_json.HttpError("timed out")
    monkeypatch.setattr(gcal_sync, "_post_gas", slow)
    sheet_sync.flush(db)
    db.expire_all()
    items = crud.get_setting(db, sheet_cache.OUTBOX_KEY)
    assert [o["last_try"] for o in items] == [NOON.timestamp(), later.timestamp()]


def test_completes_pending_counts_only_queued_completes(db, gas, client):
    """画面の速い読み直しの目安：送信待ちの完了（pending）だけを数える。時間の行の pending・思考メモは数えない"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.mode = "offline"
    _record(db, minutes=30, sheet_task_id="T001")
    client.post("/api/sheet/memo", json={"text": "考えたこと"})
    sheet_sync.flush(db)
    v = sheet_view.view(db)
    assert v["outbox_count"] == 2 and v["completes_pending"] == 0


def test_17_double_complete(db, gas, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.mode = "offline"
    a = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5}).json()
    b = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5}).json()
    assert a["sent"] is False and b.get("already") is True
    assert len(crud.get_setting(db, sheet_cache.OUTBOX_KEY)) == 1
    v = sheet_view.view(db)
    assert v["outbox_count"] == 1 and v["today_tasks"][0]["sending"] is True


def test_18_complete_with_never_sent_time_merges(db, gas, client):
    """一度も送っていない時間だけ、送らずに実際(分)に含める（merged）"""
    gas.task("T001", "レポート", done_min=10)
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=30, sheet_task_id="T001")      # まだ送っていない（tries=0）
    pre = sheet_sync.complete_preview(db, "T001")
    assert (pre["done_min"], pre["unsent_min"], pre["minutes"], pre["in_flight_min"]) == (10, 30, 40, 0)
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": pre["minutes"]}).json()
    assert r["queued"] is True
    db.expire_all()
    assert _rows(db)[0].state == "merged"
    _loop(db)
    assert gas.done[0]["minutes"] == 40 and gas.adds() == 0   # 時間は送らず、実際(分)に含めた


def test_18b_in_flight_time_is_sent_with_same_req_before_complete(db, gas, client, at_time):
    """点検 3：1回以上送った（時間切れ）分は、完了の前に同じ req_id で送る。二重にも欠けにもならない"""
    gas.task("T001", "レポート", done_min=10)
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=30, sheet_task_id="T001")
    gas.mode, gas.mode_once = "lose_reply", True        # シートには足されたが返事が消えた
    sheet_sync.flush(db)
    row = _rows(db)[0]
    assert (row.state, row.tries, gas.tasks[0]["done_min"]) == ("pending", 1, 40)
    _later(at_time, 5)
    pre = client.get("/api/sheet/complete_preview/T001").json()   # 開いたときに同じ番号で送る → duplicate
    db.expire_all()
    assert _rows(db)[0].state == "sent" and gas.tasks[0]["done_min"] == 40
    assert (pre["done_min"], pre["unsent_min"], pre["minutes"], pre["in_flight_min"]) == (40, 0, 40, 0)
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": pre["minutes"]}).json()
    _loop(db)
    assert r["queued"] is True and gas.done[0]["minutes"] == 40      # 二重にならない


def test_18c_in_flight_still_offline_blocks_complete(db, gas, client, at_time):
    """送る途中の分が送れないうちは完了にしない（含めると二重、含めないと欠けるかもしれない）"""
    gas.task("T001", "レポート", done_min=10)
    sheet_sync.refresh(db, force=True)
    gas.mode = "offline"
    _record(db, minutes=30, sheet_task_id="T001")
    sheet_sync.flush(db)
    pre = sheet_sync.complete_preview(db, "T001")
    assert (pre["minutes"], pre["in_flight_min"]) == (10, 30)      # 初期値に入れない・送る途中として見せる
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 10})
    assert r.status_code == 409 and "送る途中" in r.json()["detail"]
    assert gas.done == [] and _rows(db)[0].state == "pending"
    # つながった。開き直さずに押した → 送る途中だった分は今送り、実際(分)を確かめ直してもらう（欠けない）
    gas.mode = ""
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 10})
    assert r.status_code == 409 and "開き直して" in r.json()["detail"]
    db.expire_all()
    assert _rows(db)[0].state == "sent" and gas.tasks[0]["done_min"] == 40 and gas.done == []
    pre = client.get("/api/sheet/complete_preview/T001").json()
    assert pre["minutes"] == 40
    assert client.post("/api/sheet/complete", json={"id": "T001", "minutes": 40}).json()["queued"] is True
    _loop(db)
    assert gas.done[0]["minutes"] == 40


def test_18d_unknown_time_not_merged_and_stays_to_answer(db, gas, client, at_time):
    """足せたか分からない（unknown）分は、完了の初期値に入れず merged にもしない。「答えが要るもの」に残る"""
    gas.task("T001", "レポート", done_min=10)
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=20, sheet_task_id="T001")
    gas.mode = "offline"
    sheet_sync.flush(db)
    gas.mode = ""
    _later(at_time, 5 * 3600 + 10)
    sheet_sync.flush(db)
    assert _rows(db)[0].state == "unknown"
    pre = sheet_sync.complete_preview(db, "T001")
    assert (pre["minutes"], pre["unknown_min"]) == (10, 20)
    assert client.post("/api/sheet/complete", json={"id": "T001", "minutes": 10}).json()["queued"] is True
    _loop(db)
    assert _rows(db)[0].state == "unknown"
    assert [(n["kind"], n["state"]) for n in sheet_view.view(db)["need_answer"]] == [("time", "unknown")]


def test_18e_complete_without_minutes_sends_time_first(db, gas, client):
    """点検 4：初期値が読めず実際(分)が空のとき、時間は merged にせず先に送り、実際(分)はシートのやった時間"""
    gas.task("T001", "レポート", done_min=10)
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=30, sheet_task_id="T001")
    assert client.post("/api/sheet/complete", json={"id": "T001"}).json()["queued"] is True
    db.expire_all()
    assert _rows(db)[0].state == "sent" and gas.adds() == 1   # 実際(分)が空：時間は押したときに先に送る
    _loop(db)
    assert gas.done[0].get("minutes") in (None, 40)


def test_complete_refused_while_measuring_and_time_after_done_stays_local(db, gas, client, at_time):
    """点検 4：計測中のやることは完了を押せない。完了の直後に届いた記録はアプリにだけ残す（シートに無い）"""
    gas.task("T001", "レポート", done_min=0)
    sheet_sync.refresh(db, force=True)
    widget_state.remember_sheet_pick("レポート", "T001")
    w = widget_state.widget
    try:   # 小窓が「レポート」を計測している（行の ▶ で始めた）
        w.last_ping, w.running, w.task, w.started_at = NOON.timestamp(), True, "レポート", NOON.timestamp() - 600
        assert sheet_sync.measuring_ids(db) == {"T001"}
        pre = client.get("/api/sheet/complete_preview/T001").json()
        r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 0})
        assert r.status_code == 409 and "計測中" in r.json()["detail"]
    finally:
        w.reset()
    assert pre["measuring"] is True
    assert client.post("/api/sheet/complete", json={"id": "T001", "minutes": 0}).json()["queued"] is True
    _loop(db)
    _record(db, minutes=15, sheet_task_id="T001")       # 完了の直後に届いた記録
    row = _rows(db)[-1]
    assert row.state == "local" and row.error == sheet_time.AFTER_DONE_TEXT
    sheet_sync.flush(db)
    assert gas.adds() == 0


def test_complete_name_mismatch_then_drop_restores(db, gas, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.tasks[0]["name"] = "別のレポート"
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5}).json()
    assert r["queued"] is True and sheet_view.view(db)["today_tasks"][0]["done"] is True
    _loop(db)
    assert _outbox_states(db) == ["mismatch"]
    row = sheet_view.view(db)["today_tasks"][0]
    assert row["done"] is False and row["complete_refused"] is True     # 行を戻し、答えが要ると出す
    r2 = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5})
    assert r2.status_code == 409 and "答えが要るもの" in r2.json()["detail"]   # 2つめの完了を積まない
    need = sheet_view.view(db)["need_answer"]
    assert need[0]["action"] == "task_complete" and need[0]["now_name"] == "別のレポート"
    client.post("/api/sheet/resolve", json={"kind": "outbox", "key": need[0]["req_id"], "answer": "drop"})
    db.expire_all()
    assert crud.get_setting(db, sheet_cache.OUTBOX_KEY) == []
    assert sheet_view.view(db)["today_tasks"][0]["done"] is False


def test_16_phone_pending_then_pc(db, gas, client):
    gas.task("T001", "レポート")
    gas.pending.append({"id": "T001", "name": "レポート", "at": "2026-12-03 08:00"})
    sheet_sync.refresh(db, force=True)
    v = sheet_view.view(db)
    assert [p["id"] for p in v["pending"]] == ["T001"]
    assert client.post("/api/sheet/pending_clear", json={"id": "T001"}).json()["queued"] is True
    assert sheet_view.view(db)["pending"] == []         # 送る前から出さない
    _loop(db)
    assert gas.pending == [] and sheet_view.view(db)["pending"] == []
    # 完了にした（スマホの保留も消える）
    gas.pending.append({"id": "T001", "name": "レポート", "at": "2026-12-03 09:00"})
    client.post("/api/sheet/complete", json={"id": "T001"})
    _loop(db)
    assert gas.pending == []


def test_complete_not_found_counts_as_done(db, gas, client):
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    gas.tasks.clear()                         # 人がシートで完了のタブへ移した
    r = client.post("/api/sheet/complete", json={"id": "T001", "minutes": 5}).json()
    assert r["queued"] is True
    _loop(db)
    assert _outbox_states(db) == []


def test_memo_kept_until_sent(db, gas, client, at_time):
    gas.mode = "offline"
    r = client.post("/api/sheet/memo", json={"text": "考えたこと"}).json()
    assert r["sent"] is False
    assert crud.get_setting(db, sheet_cache.OUTBOX_KEY)[0]["payload"]["text"] == "考えたこと"
    gas.mode = ""
    _later(at_time, 61)
    sheet_sync.flush(db)
    assert gas.memos == ["考えたこと"] and crud.get_setting(db, sheet_cache.OUTBOX_KEY) == []
    assert client.post("/api/sheet/memo", json={"text": "  "}).status_code == 422


def test_writes_are_pc_only(db, gas, client):
    headers = {"Tailscale-User-Login": "someone@example.com"}
    for path, body in (("/api/sheet/complete", {"id": "T001"}), ("/api/sheet/memo", {"text": "x"}),
                       ("/api/sheet/pending_clear", {"id": "T001"}), ("/api/sheet/refresh", None)):
        assert client.post(path, json=body, headers=headers).status_code == 403, path


# ---------- 今日の分の問い ----------
def test_ask_when_today_min_reached(db, gas, client):
    gas.task("T002", "ES提出", today_min=50, reasons=["必要時間が上限超え"])
    sheet_sync.refresh(db, force=True)
    _record(db, content="ES提出", minutes=30, sheet_task_id="T002")
    sheet_sync.update_asks(db)   # 問いを足すのは裏のループ（1か所）
    assert sheet_view.view(db)["asks"] == []
    _record(db, content="ES提出", minutes=25, end=NOON + timedelta(hours=1), sheet_task_id="T002")
    sheet_sync.update_asks(db)   # 問いを足すのは裏のループ（1か所）
    v = sheet_view.view(db)
    assert [(a["id"], a["kind"]) for a in v["asks"]] == [("T002", "today_min")]
    assert v["today_tasks"][0]["reached"] is True
    r = client.post("/api/sheet/ask", json={"id": "T002", "answer": "not_yet"}).json()
    assert r["open_complete"] == ""
    _record(db, content="ES提出", minutes=10, end=NOON + timedelta(hours=2), sheet_task_id="T002")
    sheet_sync.update_asks(db)   # 問いを足すのは裏のループ（1か所）
    assert sheet_view.view(db)["asks"] == []       # その日はもう聞かない


def test_ask_urgent_after_record_and_all_done(db, gas, client):
    gas.task("T001", "レポート", reasons=["締切が今日"], due=TODAY)
    sheet_sync.refresh(db, force=True)
    _record(db, content="レポート", minutes=10)
    sheet_sync.update_asks(db)   # 問いを足すのは裏のループ（1か所）
    assert [a["kind"] for a in sheet_view.view(db)["asks"]] == ["urgent"]
    assert client.post("/api/sheet/ask", json={"id": "T001", "answer": "all_done"}).json()["open_complete"] == "T001"


# ---------- 二重を除く・カレンダー ----------
def test_27_28_33_hide_duplicates(db, gas):
    gas.task("T001", "レポート", cal_id="ev-deadline", due=TODAY)
    gas.events = [{"id": "E001", "date": TODAY, "start": "09:00", "end": "10:30", "category": "大学",
                   "title": "【大学】実験（直した）", "name": "実験（直した）", "place": "", "memo": "", "status": "",
                   "cal_id": "ev-class"}]
    sheet_sync.refresh(db, force=True)
    cache = sheet_cache.load_cache()
    google = [
        {"id": "ev-class", "date": TODAY, "title": "【大学】実験", "sheetId": ""},       # 予定タブのカレンダーID と同じ（28）
        {"id": "ev-deadline", "date": TODAY, "title": "【大学・締切】レポート", "sheetId": ""},   # やることのカレンダーID
        {"id": "ev-x", "date": TODAY, "title": "写しの予定", "sheetId": "E001"},             # 印がある
        {"id": "ev-y", "date": TODAY, "title": "写しの予定（行が無い）", "sheetId": "E099"},  # 印があるが行が無い（27）
        {"id": "ev-z", "date": TODAY, "title": "ふつうの予定", "sheetId": ""},              # 印が付く前に失敗した写し（33）
    ]
    assert [g["id"] for g in sheet_view.hide_duplicates(google, cache)] == ["ev-y", "ev-z"]
    assert sheet_view.hide_duplicates(google, None) == google    # 写しが無ければ隠さない
    items = sheet_view.sheet_items_for(cache, TODAY)
    assert [(i["kind"], i["title"]) for i in items] == [("due", "レポート"), ("event", "実験（直した）")]


def test_calendar_day_uses_sheet_and_hides_google_copy(db, gas, client):
    gas.events = [{"id": "E001", "date": TODAY, "start": "09:00", "end": "10:30", "category": "大学",
                   "title": "【大学】実験", "name": "実験", "place": "", "memo": "", "status": "", "cal_id": ""}]
    sheet_sync.refresh(db, force=True)
    db.add(models.GoogleEvent(event_id="g1", title="【大学】実験", allday=False, date=TODAY, end_date=TODAY,
                              start="09:00", end="10:30", location="", created="", sheet_id="E001"))
    db.add(models.GoogleEvent(event_id="g2", title="歯医者", allday=False, date=TODAY, end_date=TODAY,
                              start="15:00", end="16:00", location="", created="", sheet_id=""))
    db.commit()
    day = client.get(f"/api/life/day?date={TODAY}").json()
    assert [g["title"] for g in day["google"]] == ["歯医者"]
    assert [s["title"] for s in day["sheet"]] == ["実験"]
    assert "notion" not in day
    month = client.get("/api/life/calendar?month=2026-12").json()
    d = next(x for x in month["days"] if x["date"] == TODAY)
    assert [s["title"] for s in d["sheet"]] == ["実験"] and [g["title"] for g in d["google"]] == ["歯医者"]


def test_30_sheet_done_min_and_app_measured_shown_side_by_side(db, gas):
    gas.task("T001", "レポート", done_min=200)   # 人がシートのやった時間を直接直した
    sheet_sync.refresh(db, force=True)
    _record(db, minutes=30, sheet_task_id="T001")
    v = sheet_view.view(db)["today_tasks"][0]
    assert v["done_min"] == 200 and v["measured_today"] == 30
    assert sheet_time.history(db, "T001")["measured"] == 30


# ---------- 上限の分数 ----------
def test_31_cap_is_423_while_restricted(db, gas, client, monkeypatch):
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": False, "game_base": False,
                                                                     "unmet": [], "goal_met": False})
    r = client.put("/api/sheet/cap", json={"minutes": 120})
    assert r.status_code == 423
    monkeypatch.setattr(gate, "gate_state", lambda db, now=None: {"tasks_done": True, "game_base": True})
    r = client.put("/api/sheet/cap", json={"minutes": 120})
    assert r.status_code == 200 and gas.cap == 120
    assert client.put("/api/sheet/cap", json={"minutes": 5}).status_code == 422


# ---------- そのほか ----------
def test_view_does_not_call_apps_script(db, gas, client):
    n = len(gas.calls)
    client.get("/api/sheet/view")
    assert len(gas.calls) == n


def test_sheet_tasks_never_feed_gate(db, gas):
    """シートのやることは並べて出すだけで、解放の条件・必須には使わない（第5段階まで）"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)
    before = gate.gate_state(db)
    gas.task("T002", "もう一つ")
    sheet_sync.refresh(db, force=True)
    after = gate.gate_state(db)
    assert before["tasks_done"] == after["tasks_done"]
    assert clock.today_str() == TODAY


# ---------- 点検 5・9 ----------
def test_asks_are_added_only_by_the_loop(db, gas):
    """問いを書くのは sheet_sync.update_asks だけ（記録の処理は sheet_asks を書かない）"""
    gas.task("T001", "レポート", reasons=["締切が今日"], due=TODAY)
    sheet_sync.refresh(db, force=True)
    _record(db, content="レポート", minutes=10)
    assert crud.get_setting(db, sheet_cache.ASKS_KEY) in (None, [])
    sheet_sync.step(db)
    assert [a["kind"] for a in crud.get_setting(db, sheet_cache.ASKS_KEY)] == ["urgent"]


def test_record_survives_sheet_link_failure(db, gas, monkeypatch):
    """結び付けが失敗しても、記録（勉強時間）は残る"""
    gas.task("T001", "レポート")
    sheet_sync.refresh(db, force=True)

    def boom(*a, **k):
        raise RuntimeError("壊れた sheet_day")
    monkeypatch.setattr(sheet_time, "record_link", boom)
    rec = _record(db, minutes=25, sheet_task_id="T001")
    assert rec.logs and db.get(models.ActivityLog, rec.logs[0].id).minutes == 25
    assert _rows(db) == []
