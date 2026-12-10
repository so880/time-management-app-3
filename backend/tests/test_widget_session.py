"""小窓の計測の流れ（widget/session.py の TimerSession：Qt を使わない）と、置き場所の計算（widget/geometry.py）のテスト。
止める→何をやったか選ぶ→記録（終えた時刻を end_at で送る）・閉じる・再起動からの引き継ぎ・送り直すかの判断"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
from widget import geometry, session, state  # noqa: E402


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "SESSION_FILE", tmp_path / "quick_widget_session.json")
    return Clock()


def pending():
    return state.load()["pending"]


# ---------- 止める → 何をやったか選ぶ → 記録 ----------
def test_stop_pick_record_uses_stop_time_as_end_at(clock):
    """W-H1：あとで決めるで止めてから選ぶまでに2分以上かかっても、終えた時刻（止めた時刻）で記録する"""
    s = session.TimerSession(clock)
    assert s.start()
    clock.t += 25 * 60 + 10
    stopped_at = clock.t
    assert s.stop() == ("await", 25)
    assert not s.can_start()                     # 選び終えるまで次の計測は始めない
    assert [x.get("await") for x in pending()] == [True]   # 選ぶ間も控えに残っている（強制終了されても失わない）
    clock.t += 300                               # 選ぶのに5分かかった
    item = s.finish("ES対策")
    assert item == {"task": "ES対策", "minutes": 25, "at": stopped_at}
    assert pending() == [item]                   # 仮の記録が本当の記録に置き換わった
    payload = session.record_payload(item)
    assert payload["end_at"] == stopped_at and payload["minutes"] == 25 and payload["content"] == "ES対策"
    s.reset()
    assert s.can_start() and s.task is None


def test_stop_with_task_records_immediately_and_skip(clock):
    s = session.TimerSession(clock)
    s.select("  SPI ")
    s.start()
    clock.t += 30
    kind, item = s.stop()
    assert kind == "record" and item == {"task": "SPI", "minutes": 1, "at": clock.t}   # 1秒以上なら最低1分
    assert pending() == [item]
    state.remove_sent([item])
    # 記録しない
    s.reset()
    s.start()
    clock.t += 120
    assert s.stop() == ("await", 2)
    assert s.finish(None) is None
    assert pending() == []


def test_close_while_running_and_while_picking(clock):
    s = session.TimerSession(clock)
    s.select("英単語")
    s.start()
    clock.t += 600
    out = s.close()
    assert out == [{"task": "英単語", "minutes": 10, "at": clock.t}]
    assert pending() == out and state.load()["session"] is None
    state.remove_sent(out)
    # 何をやったか選ぶ前に閉じた：「勉強」として、止めた時刻で
    s2 = session.TimerSession(clock)
    s2.start()
    clock.t += 180
    stopped = clock.t
    s2.stop()
    clock.t += 1000
    assert s2.close() == [{"task": "勉強", "minutes": 3, "at": stopped}]
    assert [x.get("await") for x in pending()] == [None]
    # 計測していなければ何も送らない
    assert session.TimerSession(clock).close() == []


def test_restart_restore_resumes_or_records(clock):
    s = session.TimerSession(clock)
    s.select("ES")
    s.start()
    clock.t += 125
    s.save()
    # 再起動（10分以内）：続きから
    clock.t += 30
    assert session.TimerSession(clock).restore() == ("resume", 125, "ES")
    # 長く止まっていた：止まった時点までを記録に回す（at は最後に保存した時刻）
    saved_at = clock.t - 30
    clock.t += 3600
    assert session.TimerSession(clock).restore() == ("idle", True)
    assert pending() == [{"task": "ES", "minutes": 2, "at": saved_at}]
    assert state.load()["session"] is None


def test_ping_payload(clock):
    s = session.TimerSession(clock)
    assert s.ping_payload() == {"alive": True, "running": False, "sent_at": clock.t, "awaiting": False,
                                "features": ["auto"]}   # 自動の計測を扱える版（2026-11-19）
    s.select("ES")
    s.start(resume_sec=90)
    clock.t += 10
    assert s.ping_payload() == {"alive": True, "running": True, "task": "ES", "elapsed_sec": 100,
                                "started_at": clock.t - 100, "sent_at": clock.t, "awaiting": False,
                                "features": ["auto"]}
    clock.t += 1
    s.stop()
    stopped = s.ping_payload()
    assert stopped["running"] is False and stopped["sent_at"] > clock.t - 1   # 終了の知らせは前の ping より新しい


# ---------- 本体の返事 ----------
def test_record_reply_messages_use_recorded_minutes():
    item = {"task": "ES", "minutes": 25, "at": 1.0}
    assert session.record_message(item, {"recorded_minutes": 25}) == "「ES」25分を記録しました"
    assert "12分" in session.record_message(item, {"recorded_minutes": 12})
    assert "25分のうち" in session.record_message(item, {"recorded_minutes": 12})
    assert session.record_message(item, {"recorded_minutes": 0}).startswith("記録できませんでした")
    assert session.record_message(item, {"ok": True}) == "「ES」25分を記録しました"   # 古い本体（欄なし）


def test_should_retry_only_network_and_server_errors():
    assert session.should_retry(0)        # つながらない・時間切れ
    assert session.should_retry(503)
    assert not session.should_retry(400)  # 本体が受け付けない：送り直しても同じ
    assert not session.should_retry(422)


# ---------- アプリ・スマホからの指示（CommandInbox） ----------
def test_inbox_runs_same_command_once():
    """本体は ack まで同じ指示を渡し続ける：同じ番号は1回だけ実行し、ack に番号を返す"""
    box = session.CommandInbox()
    assert box.decide({"stop": True, "id": 7}, running=True, awaiting=False) == ("stop",)
    assert box.last_id == 7
    assert box.decide({"stop": True, "id": 7}, running=True, awaiting=False) is None
    assert box.decide({"start": "SPI", "id": 8}, running=False, awaiting=False) == ("start", "SPI")
    assert box.decide({"start": "SPI", "id": 8}, running=False, awaiting=False) is None   # 止めたあとに再び来ても始めない
    assert box.decide({}, running=False, awaiting=False) is None and box.last_id == 8
    assert box.decide(None, running=False, awaiting=False) is None


def test_inbox_old_backend_without_id():
    box = session.CommandInbox()
    assert box.decide({"stop": True}, running=True, awaiting=False) == ("stop",)
    assert box.decide({"stop": True}, running=False, awaiting=False) is None   # 止まっていれば何もしない
    assert box.last_id == 0


def test_inbox_queued_start_after_picking(clock):
    """W-L4：選んでいる間に届いた開始は、選び終えたら始める。止めたあと、指示なしには始まらない"""
    s = session.TimerSession(clock)
    box = session.CommandInbox()
    s.start()
    clock.t += 120
    assert box.decide({"stop": True, "id": 1}, running=s.running, awaiting=False) == ("stop",)
    assert s.stop() == ("await", 2)
    assert box.decide({"stop": True, "id": 1}, running=s.running, awaiting=True) is None   # 再送は無視
    assert not s.running and s.ping_payload()["awaiting"] is True
    assert box.decide({"start": "英語", "id": 2}, running=s.running, awaiting=s.awaiting is not None) is None
    assert not s.running
    s.finish("SPI")
    s.reset()
    assert box.take_queued(s.can_start()) == "英語"
    assert box.take_queued(s.can_start()) is None


def test_inbox_later_stop_discards_queued_start():
    """選んでいる間に覚えた開始は、後から「止めて」（や別の指示）が届いたら捨てる"""
    box = session.CommandInbox()
    assert box.decide({"start": "英語", "id": 1}, running=False, awaiting=True) is None
    assert box.queued_start == "英語"
    assert box.decide({"stop": True, "id": 2}, running=False, awaiting=True) is None
    assert box.take_queued(True) is None
    # 開始の指示の再送（同じ番号）は覚え直さない
    assert box.decide({"start": "英語", "id": 1}, running=False, awaiting=True) is None
    assert box.queued_start is None


def test_stop_with_task_does_not_restart(clock):
    """止めたあと（タスクあり）：記録して終わり。次の計測は自分で始めるまで始まらない"""
    s = session.TimerSession(clock)
    s.select("勉強")
    s.start()
    clock.t += 600
    kind, item = s.stop()
    assert kind == "record" and item["minutes"] == 10
    s.reset()
    p = s.ping_payload()
    assert not s.running and p["running"] is False and p["awaiting"] is False


# ---------- 置き場所の計算 ----------
def test_dock_positions_and_face_box():
    assert geometry.face_box("sheet") == (324, 152)
    pos = geometry.dock_positions((0, 0, 1920, 1040), 324, 152, 0)
    assert pos == {"tr": (1596, 0), "tl": (0, 0), "tc": (798, 0), "bc": (798, 888), "rm": (1596, 444)}
    # 2台目のモニター（左にずれた座標）でも作業領域の内側
    pos = geometry.dock_positions((-1280, 100, 1280, 1000), 100, 50, 12)
    assert pos["tl"] == (-1268, 112) and pos["tr"] == (-112, 112) and pos["bc"] == (-690, 1038)
    assert set(geometry.DOCK_SHAPE) == set(state.DOCKS)


def test_anchored_pos_and_clamp_and_nearest():
    assert geometry.anchored_pos(200, 100, 50, 20, ("l", "t")) == (12, 12)
    assert geometry.anchored_pos(200, 100, 50, 20, ("r", "b")) == (138, 68)
    assert geometry.anchored_pos(200, 100, 50, 20, ("c", "m")) == (75, 40)
    assert geometry.clamp_into((1900, -5, 100, 50), (0, 0, 1920, 1080)) == (1820, 0)
    screens = [(0, 0, 1920, 1080), (1920, 0, 1280, 1024)]
    assert geometry.nearest_rect((100, 100), screens) == 0
    assert geometry.nearest_rect((2000, 500), screens) == 1
    assert geometry.nearest_rect((1920, 1050), screens) == 1   # 隙間：中心が近いほう
    assert geometry.nearest_rect((0, 0), []) is None


def test_presence_mode_text():
    """在席判定の段階（ping の返事）→「記録中」の横に出す短い文"""
    assert session.presence_mode_text("trial", "2026-11-11") == "在席は試運転中（11/11から本番）"
    assert session.presence_mode_text("trial", "") == "在席は試運転中"
    assert session.presence_mode_text("on") == "本番・席にいた分を数えます"
    assert session.presence_mode_text("off") == "" and session.presence_mode_text(None) == ""


# ---- 2026-12-01：数える分（席にいた時間）を小窓に出す ----
def test_record_message_shows_counted_minutes_and_full_breakdown():
    item = {"task": "就活", "minutes": 205, "at": 1.0}
    reply = {"recorded_minutes": 205, "credited_minutes": 6,
             "counted": {"measured_min": 205, "credited_min": 6, "uncounted_min": 199,
                         "uncounted": [{"code": "camera_off", "label": "カメラ停止", "minutes": 129},
                                       {"code": "away", "label": "席にいない", "minutes": 70}],
                         "text": "計測 205分のうち、数えたのは 6分。数えなかった内訳：カメラ停止 129分・席にいない 70分"}}
    assert session.record_message(item, reply) == "「就活」205分を記録・数えたのは 6分"
    short, full = session.counted_note(reply)
    assert short == "数えたのは 6分" and "カメラ停止 129分・席にいない 70分" in full
    # 全部数えた・古い本体（欄なし）は今までどおり
    done = {"recorded_minutes": 25, "counted": {"credited_min": 25, "uncounted_min": 0, "text": "計測 25分をすべて数えました"}}
    assert session.counted_note(done) == ("", "")
    assert session.record_message({"task": "ES", "minutes": 25}, done) == "「ES」25分を記録しました"


def test_live_counted_uses_backend_credit_on_gated_day_and_measured_otherwise():
    gated = {"gating": True, "credited_min": 18, "measured_min": 24}
    assert session.live_counted(gated, 25 * 60 + 30) == (25, 18)
    assert session.live_counted_text(gated, 25 * 60) == "計測 25分／数えた 18分"
    assert session.live_counted_text(gated, 25 * 60, short=True) == "数えた 18分"
    assert session.live_counted({"gating": False, "credited_min": 0}, 25 * 60) == (25, 25)   # 試運転・オフの日
    assert session.live_counted({"gating": True, "credited_min": 40}, 25 * 60) == (25, 25)   # 計測の分を超えない
    assert session.live_counted(gated, 600, auto=True) is None   # 自動の計測は答えるまで数えない
    assert session.live_counted(None, 600) is None and session.live_counted_text(None, 600) == ""


# ---- 2026-12-01 第2弾：席を離れて止めた・1分未満の記録 ----
def test_forced_message_shows_cut_time_and_counted():
    at = __import__("datetime").datetime(2026, 12, 1, 10, 5).timestamp()
    item = {"task": "数学", "minutes": 5, "at": at}
    reply = {"recorded_minutes": 5, "counted": {"credited_min": 5, "uncounted_min": 0, "text": ""}}
    assert session.forced_message("席を離れた", item, reply) == "席を離れたので 10:05 で止めました。「数学」5分を記録しました"


def test_record_message_for_short_and_unverified():
    item = {"task": "数学", "minutes": 1, "at": 1.0}
    assert session.record_message(item, {"recorded_minutes": 0, "reason": "short"}) == "1分未満の計測なので記録しませんでした"
    msg = session.record_message(item, {"recorded_minutes": 0, "reason": "unverified"})
    assert msg.startswith("記録できませんでした") and "つながり" in msg


def test_inbox_passes_resume_for_away_stop():
    box = session.CommandInbox()
    act = box.decide({"id": 5, "stop": True, "record_reason": "席を離れた", "cut_at": 100.0, "resume": True}, True, False)
    assert act == ("forced_stop", {"reason": "席を離れた", "cut_at": 100.0, "resume": True})
