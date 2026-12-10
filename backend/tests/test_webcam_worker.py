"""📷 webcam_worker.py の部品のテスト（実際のカメラは開かない。画像は numpy で作ったもの）。

- 顔検出のモデル（YuNet）のハッシュの確認と、壊れている・無いときの Haar への切り替え
- YuNet のモデルを読み込んで、真っ黒・灰色の画像で動かす（顔は見つからない）
- サンプルの形（いちばん確からしい顔の中心）・映り方の確認の画像（JPEG・枠は割合）・まとめて送る仕組み・合言葉の読み直し
"""
import base64

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


@pytest.fixture()
def ww():
    import webcam_worker   # ログの置き場所は conftest が一時フォルダに向けたあとで読み込む
    return webcam_worker


def test_model_file_matches_recorded_hash(ww):
    assert ww.MODEL_FILE.is_file()
    assert ww.file_sha256(ww.MODEL_FILE) == ww.MODEL_SHA256
    assert ww.model_ok() is True
    assert "f12e12798e8314f7c074a6656816c048dcc95b7a" in ww.MODEL_URL   # 取得元はコミットで固定


def test_openblas_threads_set_before_numpy_is_loaded():
    """numpy の OpenBLAS のスレッドを1にする設定は、numpy を読み込む（activity_vision・cv2）より前に置く。
    新しいプロセスで読み込み、設定が入っていて numpy が読み込まれていることを確かめる（本人が決めた値はそのまま）"""
    import os
    import subprocess
    import sys
    from pathlib import Path
    desk = Path(__file__).resolve().parents[2] / "desktop"
    src = (desk / "webcam_worker.py").read_text(encoding="utf-8")
    assert src.index('os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")') < src.index("import activity_vision")
    code = ("import os, sys; sys.path.insert(0, sys.argv[1]); import webcam_worker; "
            "print(os.environ.get('OPENBLAS_NUM_THREADS'), 'numpy' in sys.modules)")
    env = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
    out = subprocess.run([sys.executable, "-c", code, str(desk)], capture_output=True, text=True, env=env, timeout=60)
    assert out.stdout.split() == ["1", "True"], out.stderr
    env["OPENBLAS_NUM_THREADS"] = "2"
    out = subprocess.run([sys.executable, "-c", code, str(desk)], capture_output=True, text=True, env=env, timeout=60)
    assert out.stdout.split() == ["2", "True"], out.stderr


def test_yunet_runs_on_blank_images(ww):
    det = ww.Detector(cv2)
    assert det.name == "yunet"
    for img in (np.zeros((240, 320, 3), np.uint8), np.full((180, 320, 3), 128, np.uint8)):
        assert det.detect(img) == []


def test_corrupt_or_missing_model_falls_back_to_haar(ww, tmp_path):
    bad = tmp_path / "m.onnx"
    bad.write_bytes(b"not a model")
    assert ww.model_ok(bad) is False
    det = ww.Detector(cv2, model_path=bad)
    assert det.name == "haar" and set(det.haar) == {"frontal", "profile", "upperbody"}
    assert det.detect(np.zeros((240, 320, 3), np.uint8)) == []
    assert ww.Detector(cv2, model_path=tmp_path / "none.onnx").name == "haar"


class FakeDetector:
    name = "fake"

    def __init__(self, faces):
        self.faces = faces

    def detect(self, small):
        return list(self.faces)


def test_make_sample_uses_best_face(ww):
    faces = [(10, 20, 30, 40, 0.5), (100, 50, 60, 80, 0.95)]
    s = ww.make_sample(1000.0, faces, 87.26, 3.0, "yunet")
    assert s == {"ts": 1000.0, "score": 0.95, "faces": 2, "brightness": 87.3, "cx": 130.0, "cy": 90.0,
                 "idle_sec": 3.0, "detector": "yunet"}
    empty = ww.make_sample(1000.0, [], 2.0, None, "haar")
    assert empty["score"] == 0.0 and empty["cx"] is None and empty["idle_sec"] is None


def test_analyze_and_preview_payload_with_fake_frame(ww):
    frame = np.full((720, 1280, 3), 200, np.uint8)
    cam = ww.Camera.__new__(ww.Camera)   # カメラは開かない
    cam.cv2 = cv2
    cam.detector = FakeDetector([(120, 20, 80, 90, 0.88)])   # 判定用（幅320）の画像の上の px
    a = cam.analyze(frame)
    assert a["scale"] == 0.25 and a["faces"][0][4] == 0.88 and a["brightness"] > 150
    p = ww.preview_payload(cv2, frame, a["faces"], a["scale"], a["brightness"], "fake")
    jpg = base64.b64decode(p["jpeg_b64"])
    assert jpg[:2] == b"\xff\xd8" and p["width"] == 480 and p["height"] == 270
    f = p["faces"][0]
    assert f == {"x": 0.375, "y": 20 / 180, "w": 0.25, "h": 0.5, "score": 0.88}
    dark = np.zeros((480, 640, 3), np.uint8)
    assert ww.frame_brightness(cv2, dark) < 10


def test_sample_buffer_sends_every_ten_seconds_and_keeps_unsent(ww):
    b = ww.SampleBuffer()
    b.add({"ts": 0}, 100.0)
    assert not b.due(105.0) and b.due(110.0)
    items = b.take()
    assert items == [{"ts": 0}] and not b.items
    b.put_back([{"ts": i} for i in range(50)], 120.0)
    assert len(b.items) == ww.KEEP_UNSENT and b.items[-1] == {"ts": 49}


def test_secret_is_reread_after_403(ww, monkeypatch):
    values = iter(["old", "new"])
    secret = ww.Secret(reader=lambda: next(values))
    seen = []

    def fake_post(path, body, timeout=3.0, method="POST", headers=None):
        seen.append(headers[ww.appctl.WORKER_SECRET_HEADER])
        if headers[ww.appctl.WORKER_SECRET_HEADER] != "new":
            raise ww.appctl.ApiError(403, "合言葉が違います")
        return {"ok": True}
    monkeypatch.setattr(ww, "api_post", fake_post)
    assert ww.send("/api/presence/ping", {"samples": []}, secret) == {"ok": True}
    assert seen == ["old", "new"]
