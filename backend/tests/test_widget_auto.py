"""⏱ 自動のタイマーの小窓の側（widget/session.py・widget/auto.py：Qt を使わない）のテスト。
- 本体の「自動で始める」は開始の時刻にさかのぼり、ping で自動の計測の番号を知らせる
- 自動の計測は小窓では記録しない（止めても・閉じても・再起動のあとも、POST /api/logs の控えを作らない）
- 自動の計測の間に手で項目を選ぶ（アプリから始める）と、手のタイマーに切り替える
- 「何をしていましたか」の選択肢と、聞く順番（「あとで」）
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
from widget import auto, session, state  # noqa: E402


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "SESSION_FILE", tmp_path / "quick_widget_session.json")
    return Clock()


def test_auto_start_backdates_and_reports_id(clock):
    s = session.TimerSession(clock)
    assert s.start(auto="auto-1", start_at=clock.t - 150)
    p = s.ping_payload()
    assert p["auto"] == "auto-1" and p["started_at"] == clock.t - 150 and p["elapsed_sec"] == 150
    assert state.load()["session"]["auto"] == "auto-1"


def test_auto_start_never_in_future(clock):
    s = session.TimerSession(clock)
    s.start(auto="auto-1", start_at=clock.t + 60)
    assert s.start_at == clock.t


def test_auto_stop_and_close_do_not_record(clock):
    s = session.TimerSession(clock)
    s.start(auto="auto-1", start_at=clock.t - 600)
    clock.t += 60
    assert s.stop() == ("auto", "auto-1")
    assert state.load()["pending"] == [] and state.load()["session"] is None
    assert "auto" not in s.ping_payload()
    s.start(auto="auto-2", start_at=clock.t - 600)
    assert s.close() == []          # 閉じても記録しない（本体が「閉じた」時刻までを保留にする）
    assert state.load()["pending"] == []


def test_manual_timer_still_records(clock):
    s = session.TimerSession(clock)
    s.select("ES")
    s.start()
    clock.t += 25 * 60
    kind, item = s.stop()
    assert kind == "record" and item["task"] == "ES" and item["minutes"] == 25


def test_restore_keeps_auto_and_never_records_it(clock):
    s = session.TimerSession(clock)
    s.start(auto="auto-1", start_at=clock.t - 300)
    clock.t += 30
    s2 = session.TimerSession(clock)
    assert s2.restore()[0] == "resume" and s2.resume_auto == "auto-1"
    # 長く止まっていた（電源断など）：自動の計測は控えに記録を作らない
    s.save()
    clock.t += 3600
    s3 = session.TimerSession(clock)
    assert s3.restore() == ("idle", False)
    assert state.load()["pending"] == []


def test_command_inbox_auto_start_and_restart():
    box = session.CommandInbox()
    act = box.decide({"id": 1, "start": auto.TASK_LABEL, "auto": {"id": "auto-1", "started_at": 5.0}},
                     running=False, awaiting=False)
    assert act == ("auto_start", auto.TASK_LABEL, {"id": "auto-1", "started_at": 5.0})
    # 何をやったか選んでいる途中には自動で始めない（覚えもしない）
    assert box.decide({"id": 2, "start": "x", "auto": {"id": "auto-2"}}, running=False, awaiting=True) is None
    assert box.queued_start is None
    # 自動の計測の間にアプリから始める：手のタイマーに切り替える
    assert box.decide({"id": 3, "start": "SPI", "replace_auto": True}, running=True, awaiting=False) == ("restart", "SPI")
    # ふつうの開始は、計測中なら何もしない（今までどおり）
    assert box.decide({"id": 4, "start": "SPI"}, running=True, awaiting=False) is None
    assert box.decide({"id": 5, "stop": True, "auto_stop": "auto-1"}, running=True, awaiting=False,
                      auto="auto-1") == ("stop",)


def test_auto_stop_carries_note_from_backend():
    """本体が自動の計測を止めたときの文（保留を作ったか・作らなかった理由）を小窓に渡す"""
    box = session.CommandInbox()
    note = "自動の計測を止めました（席を離れた）。3分で5分未満なので、数えません"
    assert box.decide({"id": 1, "stop": True, "auto_stop": "auto-1", "auto_note": note}, running=True,
                      awaiting=False, auto="auto-1") == ("auto_stop", note)


def test_auto_inbox_order_snooze_and_rev():
    box = auto.AutoInbox()
    assert box.rev_changed(1) and not box.rev_changed(1) and not box.rev_changed(None)
    box.update({"pending": [{"id": "a", "start_hm": "10:00", "end_hm": "10:30", "minutes": 30},
                            {"id": "b", "start_hm": "11:00", "end_hm": "11:20", "minutes": 20}],
                "habits": ["SPI", ""]})
    assert box.habits == ["SPI"]
    assert box.to_ask(0)["id"] == "a" and box.left(0) == 1
    box.snooze("a", 0)
    assert box.to_ask(10)["id"] == "b"
    assert box.to_ask(auto.SNOOZE_SEC + 1)["id"] == "a"
    box.answered("a")
    box.answered("b")
    assert box.to_ask(0) is None and box.left(0) == 0


def test_auto_texts_and_choices():
    item = {"id": "a", "start_hm": "10:05", "end_hm": "10:47", "minutes": 42, "reason_label": "スマホを見ていた",
            "credited_estimate": 40}
    assert auto.ask_title(item) == "10:05〜10:47 の 42分を自動で計測しました"
    body = auto.ask_body(item, left=2)
    assert "止めた理由：スマホを見ていた" in body and "席にいた 40分" in body and "ほかに 2件" in body
    assert [c[0] for c in auto.choices(["SPI", "TOEIC"])] == ["勉強", "SPI", "TOEIC", "勉強ではなかった"]
    assert auto.answer_payload(item, "habit", "SPI") == {"id": "a", "choice": "habit", "habit": "SPI"}
    assert auto.answer_payload(item, "study", "SPI") == {"id": "a", "choice": "study", "habit": ""}
    assert auto.answer_message("study", "", {"credited_minutes": 40}) == "「勉強」として 40分を数えました"
    assert auto.answer_message("no", "", {}) == "勉強ではなかった分として、数えませんでした"
