"""小窓の「疲れた」ボタンの決まり（widget/fatigue.py：Qt を使わない）のテスト（2026-12-03 依頼者の決定 5）。
- 押すと POST /api/fatigue、返事のあと undo_sec 秒は同じボタンが「取り消す」になり DELETE /api/fatigue/{id}
- 送っている途中は二度押しを送らない・計測していないときの 409 の文・止めたら取り消しの表示を消す
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
from widget import fatigue  # noqa: E402


def test_mark_then_undo_within_window():
    m = fatigue.FatigueMarks()
    assert m.label(100.0) == fatigue.LABEL
    assert m.action(100.0) == ("mark", "/api/fatigue")
    m.busy = True
    assert m.action(100.0) is None   # 送っている途中は送らない
    text = m.marked({"id": 7, "elapsed_min": 42, "undo_sec": 15}, 101.0)
    assert "始めてから 42分" in text
    assert m.label(110.0) == fatigue.UNDO_LABEL
    assert m.action(110.0) == ("undo", "/api/fatigue/7")
    assert m.label(116.5) == fatigue.LABEL   # 15秒を過ぎたら元に戻る
    assert m.action(116.5) == ("mark", "/api/fatigue")


def test_undo_result_and_failures():
    m = fatigue.FatigueMarks()
    m.marked({"id": 3, "elapsed_min": 5}, 0.0)
    assert m.until == fatigue.UNDO_SEC   # undo_sec が無ければ既定
    assert "取り消しました" in m.undone(True)
    assert m.last_id is None and not m.can_undo(1.0)
    m.marked({"id": 4, "elapsed_min": 5}, 0.0)
    assert "その他 › 疲れた" in m.undone(False)
    assert m.can_undo(1.0)   # 取り消せなかったときは、まだ取り消せる
    assert "計測していません" in m.failed(409)
    assert "応答しません" in m.failed(0)
    assert m.marked(None, 0.0) == "「疲れた」を記録できませんでした"


def test_reset_on_stop_keeps_nothing_to_undo():
    m = fatigue.FatigueMarks()
    m.marked({"id": 9, "elapsed_min": 1}, 0.0)
    m.reset()
    assert m.label(1.0) == fatigue.LABEL and m.action(1.0) == ("mark", "/api/fatigue")
