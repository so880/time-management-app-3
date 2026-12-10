"""📷 在席の調整（10分）の合図のテスト（2026-11-26 依頼者の要望：作業中でも段階の変わり目と終わりに気づけるように）。
本体：services/calibration_cue（/api/widget/command の返事の calibration）。小窓：desktop/widget/calib.py（Qt を使わない部分）。
調整の段階・判定（基準の案の作り方）は変えていないことも確かめる。インメモリ SQLite。実カメラ・実データには触れない"""
import sys
import wave
from datetime import datetime
from pathlib import Path

import pytest

from app import clock, policy, presence_api, remote_access, widget_api
from app.services import calibration_cue, presence

from .conftest import WORKER_HEADERS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
from widget import calib  # noqa: E402

T0 = datetime(2026, 11, 26, 10, 0, 0).timestamp()


@pytest.fixture()
def t(monkeypatch):
    now = [T0]
    monkeypatch.setattr(clock, "timestamp", lambda: now[0])
    monkeypatch.setattr(clock, "now", lambda: datetime.fromtimestamp(now[0]))
    monkeypatch.setattr(presence_api, "class_blocks", lambda db, day: [])
    return now


def _cue(client):
    return client.get("/api/widget/command").json().get("calibration")


def _send(client, start, plan):
    """段階ごとに決まった確からしさ・明るさのサンプルを、10秒ごとにまとめて送る（test_presence の調整と同じ形）"""
    k = 0
    for name, mins, *_ in presence.CALIBRATION_PHASES:
        score, bright = plan[name]
        for _ in range(mins * 6):
            batch = [{"ts": start + k * 10 + i * 2, "score": score, "brightness": bright} for i in range(5)]
            client.post("/api/presence/ping", json={"samples": batch}, headers=WORKER_HEADERS)
            k += 1


GOOD = {"sit": (0.9, 110), "notes": (0.7, 100), "edges": (0.75, 100), "leave": (0.0, 100), "cover": (0.0, 1)}
NO_FACE = {"sit": (0.0, 110), "notes": (0.0, 100), "edges": (0.0, 100), "leave": (0.0, 100), "cover": (0.0, 1)}


# ---------- 本体：段階ごとの合図 ----------
def test_no_cue_without_calibration(client, t):
    assert _cue(client) is None


def test_cue_follows_each_phase_and_tells_what_to_do(client, t):
    client.post("/api/presence/calibration/start")
    c = _cue(client)
    # 最初の段階：始めたのは本人がアプリを見ているときなので、音は鳴らさない（札だけ）
    assert c["kind"] == "phase" and c["index"] == 0 and c["sound"] == "" and c["sound_key"] == ""
    assert c["title"] == "在席の調整 1/5：座る" and "座って" in c["action"]
    assert c["next"] == "次：手元を見る" and c["soon"] is False
    assert c["phase_remaining_sec"] == 180 and "あと 3:00" in c["detail"] and "全体の残り 10:00" in c["detail"]
    # 段階の残り 15秒以下は「まもなく」
    t[0] = T0 + 170
    c = _cue(client)
    assert c["soon"] is True and c["id"].endswith(":p0")
    seen = []
    elapsed = 0
    for i, (name, mins, *_rest) in enumerate(presence.CALIBRATION_PHASES):
        t[0] = T0 + elapsed + 1   # 段階が変わった直後
        c = _cue(client)
        assert c["index"] == i and c["id"].endswith(f":p{i}")
        assert c["action"] == calibration_cue.PHASE_ACTION[name]
        assert c["title"].startswith(f"在席の調整 {i + 1}/5：")
        if i > 0:
            assert c["sound"] == "phase" and c["sound_key"] == f"p{i}"   # 変わり目に音
        seen.append(c["id"])
        elapsed += mins * 60
    assert len(set(seen)) == len(presence.CALIBRATION_PHASES)
    # 操作が必要な段階は、何をすればよいかが文で分かる
    leave = calibration_cue.PHASE_ACTION["leave"]
    cover = calibration_cue.PHASE_ACTION["cover"]
    assert "席を離れて" in leave and "席に戻って" in cover and "カバーを閉じて" in cover
    assert c["next"].startswith("次：終わり")   # 最後の段階


def test_end_cue_before_and_after_saving_result(client, t):
    client.post("/api/presence/calibration/start")
    _send(client, T0, GOOD)
    t[0] = T0 + presence.CALIBRATION_TOTAL_MIN * 60 + 1
    c = _cue(client)
    # 結果を保存する前（アプリの調整のページが開いていない）：時間が終わった・席に戻る・どこで結果を見るか
    assert c["kind"] == "ended" and c["sound"] == "end" and c["sound_key"] == "end"
    assert "カバーを開けて" in c["action"] and "在席判定・カメラ" in c["detail"]
    res = client.post("/api/presence/calibration/finish").json()
    assert res["outcome"]["ok"] is True
    c2 = _cue(client)
    assert c2["kind"] == "done" and c2["sound_key"] == "end" and c2["run"] == c["run"]   # 同じ合図（音は1回）
    assert "この基準を当てはめる" in c2["detail"]
    # しばらくたったら出さない
    t[0] += calibration_cue.RESULT_SHOW_SEC + 1
    assert _cue(client) is None


def test_redo_cue_when_face_is_not_found(client, t):
    """2026-11-19 の結果と同じ（いつもの姿勢で顔ありの割合 0%）→ やり直しの合図と理由"""
    client.post("/api/presence/calibration/start")
    _send(client, T0, NO_FACE)
    t[0] = T0 + presence.CALIBRATION_TOTAL_MIN * 60 + 1
    res = client.post("/api/presence/calibration/finish").json()
    assert res["outcome"]["ok"] is False and "0%" in res["outcome"]["reason"]
    c = _cue(client)
    assert c["kind"] == "redo" and c["sound"] == "redo" and c["sound_key"] == "end"
    assert "やり直し" in c["title"] and "調整を始める" in c["detail"] and "0%" in c["detail"]
    # 画面を開き直しても、前回の結果の見出しが出せる
    assert client.get("/api/presence/calibration").json()["outcome"]["ok"] is False


def test_stop_clears_cue_and_ended_cue_expires(client, t):
    client.post("/api/presence/calibration/start")
    assert _cue(client) is not None
    client.post("/api/presence/calibration/stop")
    assert _cue(client) is None
    client.post("/api/presence/calibration/start")
    t[0] = T0 + presence.CALIBRATION_TOTAL_MIN * 60 + calibration_cue.ENDED_SHOW_SEC + 1
    assert _cue(client) is None   # 保存しないまま長くたったら出さない


def test_judgement_is_unchanged_by_cue(client, t):
    """合図を足しても、基準の案（判定）は今までと同じ（test_presence の調整と同じ値）"""
    client.post("/api/presence/calibration/start")
    _send(client, T0, GOOD)
    t[0] = T0 + presence.CALIBRATION_TOTAL_MIN * 60 + 1
    res = client.post("/api/presence/calibration/finish").json()
    assert res["result"]["score"] == 0.7 and res["result"]["notes"] == []


def test_widget_command_is_not_writable_from_remote():
    """遠く（スマホ）から書ける API は増やしていない"""
    assert not any("calibration" in p for p in remote_access.REMOTE_WRITE_PATHS)
    assert not any("widget/command" in p for p in remote_access.REMOTE_WRITE_PATHS)


def test_command_reply_keeps_existing_fields(client, t):
    """小窓の既存の指示（開始・停止）はそのまま。合図は calibration の欄を足すだけ"""
    widget_api.widget.set_command(start="SPI")
    client.post("/api/presence/calibration/start")
    j = client.get("/api/widget/command").json()
    assert j["start"] == "SPI" and j["calibration"]["kind"] == "phase"


# ---------- 本体：結果の見出し ----------
def test_outcome_rules():
    ok = calibration_cue.outcome({"rates": {"sit": 0.9, "leave": 0.0}, "counts": {"sit": 90}, "notes": []})
    assert ok == {"ok": True, "reason": "", "notes": []}
    low = calibration_cue.outcome({"rates": {"sit": 0.0, "leave": 0.0}, "counts": {"sit": 90}, "notes": ["x"]})
    assert low["ok"] is False and "0%" in low["reason"]
    assert calibration_cue.outcome({"rates": {"sit": policy.PRESENCE_RATIO, "leave": 0.0},
                                    "counts": {"sit": 9}})["ok"] is True
    fp = calibration_cue.outcome({"rates": {"sit": 0.9, "leave": 0.2}, "counts": {"sit": 90}})
    assert fp["ok"] is False and "離れていても" in fp["reason"]
    none = calibration_cue.outcome({"rates": {}, "counts": {"sit": 0, "notes": 0, "edges": 0}})
    assert none["ok"] is False and "サンプル" in none["reason"]
    # カバーが無いだけ（暗さの基準を変えない）はやり直しにしない（注意として出す）
    cover = calibration_cue.outcome({"rates": {"sit": 0.9, "leave": 0.0}, "counts": {"sit": 90},
                                     "notes": ["カバーを閉じても暗くなりませんでした"]})
    assert cover["ok"] is True and cover["notes"]


# ---------- 小窓：札と音の決め方 ----------
def _c(cid, sound="", key="", **kw):
    return {"id": f"r1:{cid}", "run": "r1", "sound": sound, "sound_key": key, "title": "t", "action": "a", **kw}


def test_inbox_plays_each_sound_once_and_hides():
    box = calib.CalibInbox()
    assert box.decide(None) is None
    assert box.decide(_c("p0")) == ("show", _c("p0"), "")
    assert box.decide(_c("p1", "phase", "p1"))[2] == "phase"
    assert box.decide(_c("p1", "phase", "p1"))[2] == ""          # 同じ合図は1回だけ鳴らす
    assert box.decide(_c("ended", "end", "end"))[2] == "end"
    assert box.decide(_c("done", "end", "end"))[2] == ""          # 保存した結果は同じ「終わり」なので鳴らさない
    assert box.decide(None) == ("hide",)
    assert box.decide(None) is None


def test_inbox_close_until_next_phase():
    box = calib.CalibInbox()
    box.decide(_c("p1", "phase", "p1"))
    box.close()
    assert box.decide(_c("p1", "phase", "p1")) is None            # 閉じた合図は出さない
    assert box.decide(_c("p2", "phase", "p2"))[0] == "show"       # 次の段階でまた出す（音つき）


def test_card_texts_soon():
    title, action, detail, nxt = calib.card_texts({"title": "T", "action": "A", "detail": "D", "next": "次：席を離れる",
                                                   "soon": True})
    assert (title, action, detail) == ("T", "A", "D") and nxt == "まもなく次の段階：席を離れる"
    assert calib.card_texts({"next": "次：席を離れる"})[3] == "次：席を離れる"


def test_tones_are_short(tmp_path):
    for kind in calib.TONES:
        p = calib.make_tone(tmp_path / f"{kind}.wav", kind)
        with wave.open(str(p)) as w:
            sec = w.getnframes() / w.getframerate()
        assert 0.5 <= sec <= 1.0   # 短い音（段階の変わり目と終わりだけ鳴らす）
