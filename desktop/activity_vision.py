"""📷 「勉強ではない」状態の判定に使う数値（特徴量）をカメラの1枚から取り出す（2026-11-11 依頼者の承認）。

webcam_worker.py だけが使う（カメラを開くのは webcam_worker だけ）。画像は保存しない・送らない。
ここで作るのは数値だけで、「スマホ」「リクライニング」の判定そのもの（しきい値・1分の割合・続いた分数）は
本体（backend/app/policy.py の ACTIVITY_* と services/activity.py）が行う。

使うモデル（OpenCV Zoo。どれも Apache License 2.0：models/LICENSE-opencv_zoo_apache-2.0.txt、
取得元・SHA256 は下の MODELS と models/NOTICE-activity_models.txt。読み込む前にハッシュを確かめ、違えば使わない）
  person … 人の検出（MediaPipe Pose の person detector。224×224）
  pose   … 姿勢の推定（MediaPipe Pose。33点＋補助6点。256×256）
  palm   … 手のひらの検出（MediaPipe Hands の palm detector。192×192）
  hand   … 手の21点（MediaPipe Hands の landmark。224×224）
  phone  … 物の検出（NanoDet-Plus m 1.5x 416。COCO の 80 種類のうち「cell phone」だけを見る）
前処理・後処理は OpenCV Zoo の mp_persondet.py / mp_pose.py / mp_palmdet.py / mp_handpose.py / nanodet.py
（Apache License 2.0）に沿って書き直したもの（使わない出力＝人の形の切り抜き・手の左右などは計算しない）。
SSD のアンカーは数表の代わりに MediaPipe の決まり（ssd_anchors）で作る（OpenCV Zoo の数表と同じ値になることを確認済み）。

重さ（CPU・1スレッド・この PC の実測は docs/HANDOFF.md）を抑えるため：
  - 人の検出＋姿勢は毎回（約2秒ごと）
  - 物の検出（いちばん重い）は、評価の間は毎回、それ以外は「キーボード・マウスの操作がしばらく無く、
    頭が基準より下を向いている」ときだけ（スマホの判定は4つの条件がそろったときだけなので、ほかの条件が
    そろわないときに物の検出をしても結果は変わらない）
  - 手の検出は、評価の間は毎回、それ以外はスマホらしい物が見つかったときだけ
"""
import hashlib
import math
import time
from pathlib import Path

import numpy as np

MODELS_DIR = Path(__file__).resolve().parent / "models"
ZOO_COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"   # OpenCV Zoo のこのコミットのファイルに固定
ZOO_URL = "https://github.com/opencv/opencv_zoo/raw/" + ZOO_COMMIT + "/models/{dir}/{file}"
# 名前 → (ファイル名, OpenCV Zoo のフォルダ, SHA256)
MODELS = {
    "person": ("person_detection_mediapipe_2023mar.onnx", "person_detection_mediapipe",
               "47fd5599d6fa17608f03e0eb0ae230baa6e597d7e8a2c8199fe00abea55a701f"),
    "pose": ("pose_estimation_mediapipe_2023mar.onnx", "pose_estimation_mediapipe",
             "9d89c599319a18fb7d2e28451a883476164543182bafca5f09eb2cf767ed2f3f"),
    "palm": ("palm_detection_mediapipe_2023feb.onnx", "palm_detection_mediapipe",
             "78ff51c38496b7fc8b8ebdb6cc8c1abb02fa6c38427c6848254cdaba57fcce7c"),
    "hand": ("handpose_estimation_mediapipe_2023feb.onnx", "handpose_estimation_mediapipe",
             "db0898ae717b76b075d9bf563af315b29562e11f8df5027a1ef07b02bef6d81c"),
    "phone": ("object_detection_nanodet_2022nov.onnx", "object_detection_nanodet",
              "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186"),
}

PERSON_SCORE = 0.5      # 人の検出の確からしさ（OpenCV Zoo の例と同じ）
POSE_CONF = 0.8         # 姿勢の推定の確からしさ（これ未満は姿勢なし）
PALM_SCORE = 0.6        # 手のひらの検出（OpenCV Zoo の例と同じ）
HAND_CONF = 0.9         # 手の21点の確からしさ（OpenCV Zoo の例と同じ）
PHONE_CLASS = 67        # COCO の 80 種類のうち「cell phone」の番号
PHONE_MIN_REPORT = 0.05   # これ未満のスマホらしさは 0 として送る（小さな値の揺れを送らない）
MAX_HANDS = 2
# 姿勢の点の番号（MediaPipe Pose）
NOSE, L_EAR, R_EAR, L_SHOULDER, R_SHOULDER = 0, 7, 8, 11, 12
POINT_VIS = 0.5         # 点が見えている確からしさ（visibility）。これ未満の点は使わない


def model_url(name: str) -> str:
    file, folder, _sha = MODELS[name]
    return ZOO_URL.format(dir=folder, file=file)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def model_path(name: str, models_dir: Path = MODELS_DIR) -> Path:
    return Path(models_dir) / MODELS[name][0]


def check_models(models_dir: Path = MODELS_DIR) -> dict[str, str]:
    """使えないモデル {名前: 理由}（全部使えれば空）"""
    bad = {}
    for name, (_file, _folder, sha) in MODELS.items():
        p = model_path(name, models_dir)
        try:
            if not p.is_file():
                bad[name] = "ファイルがありません"
            elif file_sha256(p) != sha:
                bad[name] = "ハッシュが記録と違います"
        except OSError as e:
            bad[name] = f"読めません（{e}）"
    return bad


# ---------- SSD のアンカー（MediaPipe の SsdAnchorsCalculator：fixed_anchor_size・縦横比 1 の2個ずつ） ----------
def ssd_anchors(size: int, strides: tuple[int, ...]) -> np.ndarray:
    """アンカーの中心 [(cx, cy)]（0〜1）。同じ間隔の層はまとめ、1層につき2個ずつ"""
    out = []
    i = 0
    while i < len(strides):
        stride, per = strides[i], 0
        while i < len(strides) and strides[i] == stride:
            per += 2
            i += 1
        grid = math.ceil(size / stride)
        for y in range(grid):
            for x in range(grid):
                out.extend([((x + 0.5) / grid, (y + 0.5) / grid)] * per)
    return np.array(out, dtype=np.float32)


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(np.asarray(x, dtype=np.float64), -100, 100)))


def _letterbox_square(cv2, image, size: int):
    """縦横比を保って size×size に縮め、足りない分を黒で埋める → (画像, (左, 上) の余白を元の画像の px にした値)"""
    h, w = image.shape[:2]
    ratio = min(size / h, size / w)
    pad = np.array([0.0, 0.0])
    if h != size or w != size:
        nh, nw = int(h * ratio), int(w * ratio)
        image = cv2.resize(image, (nw, nh))
        top, left = (size - nh) // 2, (size - nw) // 2
        pad[:] = (left, top)
        image = cv2.copyMakeBorder(image, top, size - nh - top, left, size - nw - left, cv2.BORDER_CONSTANT,
                                   value=(0, 0, 0))
    return image, (pad / ratio).astype(np.int32)


def _ssd_decode(cv2, out_boxes, out_scores, anchors, size: int, orig_wh, pad, score_th: float, n_kps: int,
                nms: float = 0.3, top_k: int = 5000):
    """MediaPipe の SSD の出力 → [(box[x1,y1,x2,y2], kps[n,2], score)]（元の画像の px。確からしい順）"""
    score = _sigmoid(out_scores[0, :, 0])
    delta = out_boxes[0, :, 0:4]
    kps_delta = out_boxes[0, :, 4:4 + n_kps * 2]
    scale = float(max(orig_wh))
    cxy = delta[:, :2] / size
    wh = delta[:, 2:] / size
    boxes = np.concatenate([(cxy - wh / 2 + anchors) * scale, (cxy + wh / 2 + anchors) * scale], axis=1)
    boxes -= [pad[0], pad[1], pad[0], pad[1]]
    keep = cv2.dnn.NMSBoxes(boxes.tolist(), score.tolist(), score_th, nms, top_k=top_k)
    out = []
    for k in np.array(keep).reshape(-1):
        kp = kps_delta[k].reshape(-1, 2) / size + anchors[k]
        out.append((boxes[k], kp * scale - pad, float(score[k])))
    out.sort(key=lambda x: -x[2])
    return out


# ---------- 人の検出・姿勢 ----------
class PersonDetector:
    SIZE = 224

    def __init__(self, cv2, path: Path):
        self.cv2 = cv2
        self.net = cv2.dnn.readNet(str(path))
        self.anchors = ssd_anchors(self.SIZE, (8, 16, 32, 32, 32))

    def detect(self, frame) -> list:
        """[(box, kps[4,2], score)]。kps：腰の中心・全身の点・肩の中心・上半身の点"""
        cv2 = self.cv2
        h, w = frame.shape[:2]
        img = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        img = (img - 0.5) * 2.0
        img, pad = _letterbox_square(cv2, img, self.SIZE)
        self.net.setInput(np.transpose(img, (2, 0, 1))[np.newaxis])
        boxes, scores = self.net.forward(self.net.getUnconnectedOutLayersNames())
        return _ssd_decode(cv2, boxes, scores, self.anchors, self.SIZE, (w, h), pad, PERSON_SCORE, 4)


class PoseEstimator:
    SIZE = 256

    def __init__(self, cv2, path: Path):
        self.cv2 = cv2
        self.net = cv2.dnn.readNet(str(path))

    def estimate(self, frame, person_kps):
        """人の検出の4点 → (点[39,5]（x, y, z, 見えている確からしさ, 写っている確からしさ。元の画像の px）, 確からしさ)。
        確からしさが POSE_CONF 未満なら None"""
        cv2 = self.cv2
        hip = np.array(person_kps[0], dtype=np.float64)
        full = np.array(person_kps[1], dtype=np.float64)
        dist = float(np.linalg.norm(hip - full))
        if dist < 2:
            return None
        box = np.array([hip - dist, hip + dist]).astype(np.int32)
        clipped = box.copy()
        clipped[:, 0] = np.clip(clipped[:, 0], 0, frame.shape[1])
        clipped[:, 1] = np.clip(clipped[:, 1], 0, frame.shape[0])
        crop = frame[clipped[0][1]:clipped[1][1], clipped[0][0]:clipped[1][0], :]
        if crop.size == 0:
            return None
        left, top = clipped[0] - box[0]
        right, bottom = box[1] - clipped[1]
        crop = cv2.copyMakeBorder(crop, int(top), int(bottom), int(left), int(right), cv2.BORDER_CONSTANT,
                                  value=(0, 0, 0))
        pad_bias = clipped[0] - [left, top]
        hip_c, full_c = hip - pad_bias, full - pad_bias
        radians = np.pi / 2 - np.arctan2(-(full_c[1] - hip_c[1]), full_c[0] - hip_c[0])
        radians = radians - 2 * np.pi * np.floor((radians + np.pi) / (2 * np.pi))
        angle = float(np.rad2deg(radians))
        rot = cv2.getRotationMatrix2D((float(hip_c[0]), float(hip_c[1])), angle, 1.0)
        rotated = cv2.warpAffine(crop, rot, (crop.shape[1], crop.shape[0]))
        blob = cv2.resize(rotated, (self.SIZE, self.SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)
        blob = cv2.cvtColor(blob, cv2.COLOR_BGR2RGB) / 255.0
        self.net.setInput(blob[np.newaxis])
        outs = self.net.forward(self.net.getUnconnectedOutLayersNames())
        landmarks, conf = outs[0], outs[1]
        conf = float(np.asarray(conf).reshape(-1)[0])
        if conf < POSE_CONF:
            return None
        lm = np.asarray(landmarks, dtype=np.float64).reshape(-1, 5).copy()
        lm[:, 3:] = _sigmoid(lm[:, 3:])
        wh = np.array([crop.shape[1], crop.shape[0]], dtype=np.float64)
        scale = wh / self.SIZE
        lm[:, :2] = (lm[:, :2] - self.SIZE / 2) * scale
        lm[:, :2] = _unrotate(cv2, lm[:, :2], angle, rot, wh / 2, pad_bias)
        return lm, conf


def _unrotate(cv2, pts, angle: float, rot, center_xy, pad_bias):
    """中心からの相対の点を回し戻し、元の画像の px にする（mp_pose / mp_handpose の後処理と同じ計算）"""
    coords_rot = cv2.getRotationMatrix2D((0, 0), angle, 1.0)
    rotated = np.dot(pts, coords_rot[:, :2])
    rc = np.array([[rot[0][0], rot[1][0]], [rot[0][1], rot[1][1]]])
    tc = np.array([rot[0][2], rot[1][2]])
    inv = np.c_[rc, [-np.dot(rc[0], tc), -np.dot(rc[1], tc)]]
    center = np.append(np.asarray(center_xy, dtype=np.float64), 1.0)
    orig_center = np.array([np.dot(center, inv[0]), np.dot(center, inv[1])])
    return rotated + orig_center + pad_bias


# ---------- 手 ----------
class PalmDetector:
    SIZE = 192

    def __init__(self, cv2, path: Path):
        self.cv2 = cv2
        self.net = cv2.dnn.readNet(str(path))
        self.anchors = ssd_anchors(self.SIZE, (8, 16, 16, 16))

    def detect(self, frame) -> list:
        """[(box, kps[7,2], score)]（手のひらの7点：手首の付け根・指の付け根など）"""
        cv2 = self.cv2
        h, w = frame.shape[:2]
        img, pad = _letterbox_square(cv2, frame, self.SIZE)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        self.net.setInput(img[np.newaxis])
        boxes, scores = self.net.forward(self.net.getUnconnectedOutLayersNames())
        return _ssd_decode(cv2, boxes, scores, self.anchors, self.SIZE, (w, h), pad, PALM_SCORE, 7)[:MAX_HANDS]


class HandPose:
    SIZE = 224
    PRE_ENLARGE, ENLARGE, SHIFT_Y = 4.0, 3.0, -0.4

    def __init__(self, cv2, path: Path):
        self.cv2 = cv2
        self.net = cv2.dnn.readNet(str(path))

    def _crop(self, image, box, for_rotation: bool):
        cv2 = self.cv2
        box = np.array(box, dtype=np.float64)
        wh = box[1] - box[0]
        if not for_rotation:
            box = box + np.array([0.0, self.SHIFT_Y]) * wh
        center = box.sum(axis=0) / 2
        wh = box[1] - box[0]
        half = wh * (self.PRE_ENLARGE if for_rotation else self.ENLARGE) / 2
        box = np.array([center - half, center + half]).astype(np.int32)
        box[:, 0] = np.clip(box[:, 0], 0, image.shape[1])
        box[:, 1] = np.clip(box[:, 1], 0, image.shape[0])
        crop = image[box[0][1]:box[1][1], box[0][0]:box[1][0], :]
        side = int(np.linalg.norm(crop.shape[:2]) if for_rotation else max(crop.shape[:2]))
        ph, pw = side - crop.shape[0], side - crop.shape[1]
        left, top = pw // 2, ph // 2
        crop = cv2.copyMakeBorder(crop, top, ph - top, left, pw - left, cv2.BORDER_CONSTANT, value=(0, 0, 0))
        return crop, box, box[0] - [left, top]

    def estimate(self, frame, palm):
        """手のひらの検出1つ → 手の21点（元の画像の px。[21,2]）。確からしさが HAND_CONF 未満なら None"""
        cv2 = self.cv2
        pbox = np.array(palm[0], dtype=np.float64).reshape(2, 2)
        if np.any(pbox[1] - pbox[0] < 2):
            return None
        img, big_box, bias = self._crop(frame, pbox, True)
        if img.size == 0:
            return None
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        pad_bias = np.array(bias, dtype=np.float64)
        kps = np.array(palm[1], dtype=np.float64).reshape(7, 2) - pad_bias
        p1, p2 = kps[0], kps[2]
        radians = np.pi / 2 - np.arctan2(-(p2[1] - p1[1]), p2[0] - p1[0])
        radians = radians - 2 * np.pi * np.floor((radians + np.pi) / (2 * np.pi))
        angle = float(np.rad2deg(radians))
        center = (big_box - pad_bias).sum(axis=0) / 2   # 広げた枠の中心（mp_handpose と同じ）
        rot = cv2.getRotationMatrix2D((float(center[0]), float(center[1])), angle, 1.0)
        rotated = cv2.warpAffine(img, rot, (img.shape[1], img.shape[0]))
        hom = np.c_[kps, np.ones(kps.shape[0])]
        rk = np.array([np.dot(hom, rot[0]), np.dot(hom, rot[1])])
        rbox = np.array([rk.min(axis=1), rk.max(axis=1)])
        crop, rbox2, _ = self._crop(rotated, rbox, False)
        if crop.size == 0:
            return None
        blob = cv2.resize(crop, (self.SIZE, self.SIZE), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        self.net.setInput(blob[np.newaxis])
        outs = self.net.forward(self.net.getUnconnectedOutLayersNames())
        landmarks, conf = outs[0], outs[1]
        if float(np.asarray(conf).reshape(-1)[0]) < HAND_CONF:
            return None
        lm = np.asarray(landmarks, dtype=np.float64).reshape(-1, 3)[:, :2].copy()
        wh = (rbox2[1] - rbox2[0]).astype(np.float64)
        lm = (lm - self.SIZE / 2) * float(max(wh / self.SIZE))
        center2 = rbox2.sum(axis=0) / 2
        return _unrotate(cv2, lm, angle, rot, center2, pad_bias)


# ---------- スマホ（NanoDet の cell phone） ----------
class PhoneDetector:
    SIZE = 416
    STRIDES = (8, 16, 32, 64)
    REG_MAX = 7

    def __init__(self, cv2, path: Path):
        self.cv2 = cv2
        self.net = cv2.dnn.readNet(str(path))
        self.mean = np.array([103.53, 116.28, 123.675], dtype=np.float32).reshape(1, 1, 3)
        self.std = np.array([57.375, 57.12, 58.395], dtype=np.float32).reshape(1, 1, 3)
        self.centers = []
        for s in self.STRIDES:
            n = int(self.SIZE / s)
            xv, yv = np.meshgrid(np.arange(n) * s, np.arange(n) * s)
            self.centers.append(np.column_stack((xv.flatten() + 0.5 * (s - 1), yv.flatten() + 0.5 * (s - 1))))

    def detect(self, frame) -> tuple[float, tuple | None]:
        """いちばんスマホらしいもの (確からしさ, (x1, y1, x2, y2) 元の画像の px)。無ければ (0, None)"""
        cv2 = self.cv2
        h, w = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)   # OpenCV Zoo の例（demo.py）と同じ順
        ratio = min(self.SIZE / h, self.SIZE / w)
        nh, nw = int(h * ratio), int(w * ratio)
        img = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA)
        top, left = (self.SIZE - nh) // 2, (self.SIZE - nw) // 2
        img = cv2.copyMakeBorder(img, top, self.SIZE - nh - top, left, self.SIZE - nw - left, cv2.BORDER_CONSTANT,
                                 value=0)
        img = (img.astype(np.float32) - self.mean) / self.std
        self.net.setInput(cv2.dnn.blobFromImage(img))
        outs = self.net.forward(self.net.getUnconnectedOutLayersNames())
        best, best_box = 0.0, None
        project = np.arange(self.REG_MAX + 1)
        for stride, cls, reg, centers in zip(self.STRIDES, outs[::2], outs[1::2], self.centers):
            cls = np.asarray(cls).reshape(-1, 80)
            k = int(np.argmax(cls[:, PHONE_CLASS]))
            score = float(cls[k, PHONE_CLASS])
            if score <= best:
                continue
            r = np.asarray(reg).reshape(-1, 4, self.REG_MAX + 1)[k]
            e = np.exp(r - r.max(axis=1, keepdims=True))
            d = (e / e.sum(axis=1, keepdims=True)) @ project * stride
            cx, cy = centers[k]
            x1, y1, x2, y2 = cx - d[0], cy - d[1], cx + d[2], cy + d[3]
            best = score
            best_box = (max(0.0, (x1 - left) / ratio), max(0.0, (y1 - top) / ratio),
                        min(float(w), (x2 - left) / ratio), min(float(h), (y2 - top) / ratio))
        return best, best_box


# ---------- 数値（特徴量）にする：Qt・カメラなしでテストできる計算 ----------
def face_features(face, frame_w: int, frame_h: int, scale: float) -> dict:
    """顔検出（判定用に scale 倍に縮めた画像の上の (x, y, w, h, 確からしさ)）→ 顔の大きさ・位置（画像に対する割合）"""
    if not face:
        return {"face_score": 0.0, "face_w": None, "face_cx": None, "face_cy": None}
    x, y, w, h, s = face[:5]
    x, y, w, h = (float(v) / scale for v in (x, y, w, h))
    return {"face_score": round(float(s), 3), "face_w": round(w / frame_w, 4),
            "face_cx": round((x + w / 2) / frame_w, 4), "face_cy": round((y + h / 2) / frame_h, 4)}


def pose_features(lm, conf: float | None, frame_w: int, frame_h: int) -> dict:
    """姿勢の点 [39,5] → 肩幅・肩の高さ（画像に対する割合）・頭の角度・顔と肩の縦の差（肩幅を1とした値）。
    head_pitch：耳の中点から鼻までの縦の差（＋＝鼻が耳より下＝下を向いている）。
    head_drop：鼻から肩の中点までの縦の差（大きい＝顔が肩より高い位置）。点が見えていなければ None"""
    out = {"pose_score": None, "shoulder_w": None, "shoulder_cy": None, "head_pitch": None, "head_drop": None}
    if lm is None:
        return out
    lm = np.asarray(lm, dtype=np.float64)
    out["pose_score"] = round(float(conf), 3) if conf is not None else None
    ls, rs = lm[L_SHOULDER], lm[R_SHOULDER]
    if min(ls[3], rs[3]) < POINT_VIS:
        return out
    sw = float(np.hypot(ls[0] - rs[0], ls[1] - rs[1]))
    if sw < 1.0:
        return out
    sh_y = (ls[1] + rs[1]) / 2
    out["shoulder_w"] = round(sw / frame_w, 4)
    out["shoulder_cy"] = round(sh_y / frame_h, 4)
    nose, le, re_ = lm[NOSE], lm[L_EAR], lm[R_EAR]
    if nose[3] >= POINT_VIS:
        out["head_drop"] = round((sh_y - nose[1]) / sw, 4)
        ears = [e for e in (le, re_) if e[3] >= POINT_VIS]
        if ears:
            ear_y = sum(e[1] for e in ears) / len(ears)
            out["head_pitch"] = round((nose[1] - ear_y) / sw, 4)
    return out


def hand_in_box(hands: list, box, margin: float) -> bool:
    """手の点のどれかが、スマホの枠（幅・高さの margin 倍だけ広げた範囲）の中にあるか"""
    if not hands or box is None:
        return False
    x1, y1, x2, y2 = (float(v) for v in box)
    mx, my = (x2 - x1) * margin, (y2 - y1) * margin
    for pts in hands:
        for px, py in np.asarray(pts, dtype=np.float64).reshape(-1, 2):
            if x1 - mx <= px <= x2 + mx and y1 - my <= py <= y2 + my:
                return True
    return False


def should_look_for_phone(full: bool, idle_sec, head_pitch, base_pitch, rules: dict) -> bool:
    """物の検出（重い）を動かすか。評価の間は毎回。それ以外は、操作が rules["idle_sec"] 秒以上無く、
    頭が基準より rules["pitch_gate"] 以上下を向いているときだけ（どちらかが分からなければ動かさない）"""
    if full:
        return True
    if idle_sec is None or head_pitch is None or base_pitch is None:
        return False
    return float(idle_sec) >= float(rules.get("idle_sec", 0)) and \
        float(head_pitch) - float(base_pitch) >= float(rules.get("pitch_gate", 0))


class Analyzer:
    """5つのモデルをまとめて使う。analyze(1枚) → 本体へ送る数値。モデルが1つでも使えなければ ok=False"""

    def __init__(self, cv2, models_dir: Path = MODELS_DIR, log=None):
        self.cv2 = cv2
        self.problem = check_models(models_dir)
        self.ok = not self.problem
        self.timings: dict[str, float] = {}
        if not self.ok:
            if log:
                log(f"判定用のモデルが使えません（勉強ではない状態の判定はしません）: {self.problem}")
            return
        try:
            self.person = PersonDetector(cv2, model_path("person", models_dir))
            self.pose = PoseEstimator(cv2, model_path("pose", models_dir))
            self.palm = PalmDetector(cv2, model_path("palm", models_dir))
            self.hand = HandPose(cv2, model_path("hand", models_dir))
            self.phone = PhoneDetector(cv2, model_path("phone", models_dir))
        except Exception as e:
            self.ok = False
            self.problem = {"load": f"{type(e).__name__}: {e}"}
            if log:
                log(f"判定用のモデルを読み込めません: {self.problem}")

    def _timed(self, name, fn, *args):
        t = time.perf_counter()
        try:
            return fn(*args)
        finally:
            self.timings[name] = round((time.perf_counter() - t) * 1000, 1)

    def analyze(self, frame, face, scale: float, idle_sec, full: bool, base_pitch, rules: dict) -> dict:
        """1枚 → 数値の辞書（face_*・pose_*・shoulder_*・head_*・hands・phone_score・phone_hand・idle_sec）。
        full＝評価の間（全部のモデルを毎回動かす）。base_pitch＝本人の基準の頭の角度（無ければ None）"""
        self.timings = {}
        h, w = frame.shape[:2]
        f = {**face_features(face, w, h, scale), "idle_sec": None if idle_sec is None else round(float(idle_sec), 1)}
        persons = self._timed("person", self.person.detect, frame)
        lm, conf = None, None
        if persons:
            res = self._timed("pose", self.pose.estimate, frame, persons[0][1])
            if res is not None:
                lm, conf = res
        f.update(pose_features(lm, conf, w, h))
        f.update({"hands": 0, "phone_score": 0.0, "phone_hand": False, "phone_checked": False})
        if not should_look_for_phone(full, idle_sec, f["head_pitch"], base_pitch, rules):
            return f
        score, box = self._timed("phone", self.phone.detect, frame)
        f["phone_checked"] = True
        f["phone_score"] = round(score, 3) if score >= PHONE_MIN_REPORT else 0.0
        if not full and score < float(rules.get("phone_gate", 1.0)):
            return f
        hands = []
        for palm in self._timed("palm", self.palm.detect, frame):
            pts = self._timed("hand", self.hand.estimate, frame, palm)
            if pts is not None:
                hands.append(pts)
        f["hands"] = len(hands)
        f["phone_hand"] = hand_in_box(hands, box, float(rules.get("hand_margin", 0.1)))
        return f
