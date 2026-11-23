"""勉強ではない状態の判定の、ワーカー側（activity_vision.py・webcam_worker の受け渡し）と小窓のお知らせ（widget/notice.py）の
テスト。本物のカメラは開かない（作りものの画像・点だけ）。モデルの推論は合成画像で「落ちない・何も見つけない」ことだけを見る"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
import activity_vision as av  # noqa: E402
import publish  # noqa: E402
from widget import notice  # noqa: E402

cv2 = pytest.importorskip("cv2")


# ---------- モデルのファイル ----------
def test_models_match_recorded_hashes_and_publish_list():
    assert av.check_models() == {}
    for name, (file, folder, sha) in av.MODELS.items():
        # 公開しない（2026-11-12 依頼者の決定）。公開の確かめで止まらないよう、文字として読めないものとしては通さない
        assert f"desktop/models/{file}" in publish.EXCLUDE_FILES
        assert f"desktop/models/{file}" not in publish.BINARY_OK_FILES
        assert av.ZOO_COMMIT in av.model_url(name) and folder in av.model_url(name)
    text = (ROOT / "desktop" / "models" / "NOTICE-activity_models.txt").read_text(encoding="utf-8")
    for file, _folder, sha in av.MODELS.values():
        assert file in text and sha in text
    assert "Apache License" in (ROOT / "desktop" / "models" / "LICENSE-opencv_zoo_apache-2.0.txt").read_text(encoding="utf-8")


def test_broken_model_is_not_used(tmp_path):
    for file, _f, _s in av.MODELS.values():
        (tmp_path / file).write_bytes(b"not a model")
    bad = av.check_models(tmp_path)
    assert set(bad) == set(av.MODELS) and all("ハッシュ" in v for v in bad.values())
    a = av.Analyzer(cv2, tmp_path)
    assert a.ok is False


# ---------- アンカー・数値の計算 ----------
def test_ssd_anchor_counts():
    assert av.ssd_anchors(224, (8, 16, 32, 32, 32)).shape == (2254, 2)
    assert av.ssd_anchors(192, (8, 16, 16, 16)).shape == (2016, 2)
    a = av.ssd_anchors(192, (8, 16, 16, 16))
    assert a[0].tolist() == pytest.approx([1 / 48, 1 / 48]) and a[-1].tolist() == pytest.approx([11.5 / 12, 11.5 / 12])   # OpenCV Zoo の数表の最初と最後


def _pose(nose_y=100.0, ear_y=90.0, sh_y=200.0, sh_l=150.0, sh_r=250.0, vis=0.99):
    lm = np.zeros((39, 5))
    lm[:, 3] = vis
    lm[av.NOSE] = [200, nose_y, 0, vis, vis]
    lm[av.L_EAR] = [180, ear_y, 0, vis, vis]
    lm[av.R_EAR] = [220, ear_y, 0, vis, vis]
    lm[av.L_SHOULDER] = [sh_l, sh_y, 0, vis, vis]
    lm[av.R_SHOULDER] = [sh_r, sh_y, 0, vis, vis]
    return lm


def test_pose_features():
    f = av.pose_features(_pose(), 0.95, 400, 300)
    assert f["shoulder_w"] == pytest.approx(0.25) and f["shoulder_cy"] == pytest.approx(200 / 300, abs=1e-4)
    assert f["head_pitch"] == pytest.approx(0.1) and f["head_drop"] == pytest.approx(1.0)
    down = av.pose_features(_pose(nose_y=130.0), 0.95, 400, 300)
    assert down["head_pitch"] > f["head_pitch"]                      # 下を向く＝大きくなる
    hidden = av.pose_features(_pose(vis=0.2), 0.95, 400, 300)
    assert hidden["shoulder_w"] is None and hidden["head_pitch"] is None   # 見えていない点は使わない
    assert av.pose_features(None, None, 400, 300)["pose_score"] is None


def test_face_features_scale_back_to_frame():
    f = av.face_features((40, 30, 80, 80, 0.9), 640, 480, 0.5)   # 判定用は半分に縮めた画像
    assert f["face_w"] == pytest.approx(160 / 640) and f["face_cx"] == pytest.approx(160 / 640)
    assert av.face_features(None, 640, 480, 1.0)["face_w"] is None


def test_hand_in_box():
    box = (100, 100, 140, 180)
    assert av.hand_in_box([np.array([[120, 150]])], box, 0.1) is True
    assert av.hand_in_box([np.array([[143, 150]])], box, 0.1) is True     # 広げた範囲の中
    assert av.hand_in_box([np.array([[160, 150]])], box, 0.1) is False
    assert av.hand_in_box([], box, 0.1) is False and av.hand_in_box([np.array([[120, 150]])], None, 0.1) is False


def test_phone_detector_runs_only_when_needed():
    rules = {"idle_sec": 8, "pitch_gate": 0.05}
    assert av.should_look_for_phone(True, None, None, None, rules) is True       # 評価の間は毎回
    assert av.should_look_for_phone(False, 30, 0.3, 0.1, rules) is True
    assert av.should_look_for_phone(False, 2, 0.3, 0.1, rules) is False          # 操作中
    assert av.should_look_for_phone(False, 30, 0.12, 0.1, rules) is False        # 下を向いていない
    assert av.should_look_for_phone(False, 30, 0.3, None, rules) is False        # 基準が無い


def test_analyzer_on_synthetic_frames_finds_nothing_and_reports_numbers():
    a = av.Analyzer(cv2)
    assert a.ok
    for frame in (np.zeros((480, 640, 3), np.uint8), np.full((480, 640, 3), 128, np.uint8)):
        f = a.analyze(frame, None, 0.5, 30.0, True, None, {})
        assert f["pose_score"] is None and f["phone_hand"] is False and f["hands"] == 0
        assert f["phone_checked"] is True and 0.0 <= f["phone_score"] <= 1.0
        assert {"person", "phone", "palm"} <= set(a.timings)
    f = a.analyze(np.zeros((480, 640, 3), np.uint8), None, 0.5, 30.0, False, 0.1,
                  {"idle_sec": 8, "pitch_gate": 0.05, "phone_gate": 0.4})
    assert f["phone_checked"] is False and "phone" not in a.timings      # 人がいない：物の検出は動かさない


# ---------- ワーカーの受け渡し ----------
def test_worker_sample_is_plain_json(monkeypatch):
    import json
    import webcam_worker as ww
    s = ww.ActivitySampler(cv2)
    frame = np.zeros((480, 640, 3), np.uint8)
    item = s.sample(frame, {"faces": [(10.0, 10.0, 40.0, 40.0, 0.9)], "scale": 0.5}, 1000.0, 12.0,
                    {"full": True, "rules": {}})
    json.dumps(item)   # numpy の型が残っていない
    assert item["ts"] == 1000.0 and item["face_score"] == 0.9 and "phone_checked" not in item


# ---------- 小窓のお知らせ ----------
def test_notice_inbox_ask_once_and_hide():
    box = notice.NoticeInbox()
    ask = {"id": "2026-11-11 10:01", "kind": "phone", "stage": "record", "ask": True, "block": False}
    assert box.decide(ask) == ("ask", ask)
    assert box.decide(ask) is None                       # 同じ質問は1回だけ
    assert box.decide(None) == ("hide_ask",)             # 答えた・時間切れ：本体が出さなくなったら消す
    assert box.decide(None) is None


def test_notice_inbox_block_once():
    box = notice.NoticeInbox()
    blk = {"id": "2026-11-11 10:01", "kind": "recline", "stage": "on", "ask": False, "block": True, "close_sec": 10}
    assert box.decide(blk) == ("block", blk)
    assert box.decide(blk) is None
    title, body = notice.block_texts(blk)
    assert "深くもたれた姿勢" in title and "タイマーを止めました" in body
    assert notice.close_wait_text(9.2) == "10秒後に閉じられます" and notice.close_wait_text(0) == ""
    assert "合っていましたか" in notice.ask_text({"kind": "phone"})
