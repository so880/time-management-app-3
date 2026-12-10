"""📷 Webカメラのワーカー（F22・2026-11-01 夜／在席の確かめ 2026-11-10）。PC の中だけで動き、外部には何も送らない。

やること（どれも設定でオフにできる。全部オフなら カメラは開かない）
  1. 在席判定（presence_enabled）
     約2秒ごと（policy.PRESENCE_SAMPLE_SEC）に1フレーム取り、顔検出で「顔が映っているか」と確からしさ・明るさ・
     顔の中心・キーボード／マウスの無操作の秒数を調べ、約10秒ごとにまとめて POST /api/presence/ping へ送る
     （本体が起動のたびに作る合言葉 backend/data/worker_secret.txt を見出しに付ける）。
     1分ごとの判定（P/A/D/N）と「タイマーの分のうち席にいた分」の数え方は本体（services/presence.py）。
     画像は保存しない。何をしているかは判定しない。
  2. 勉強ではない状態の判定に使う数値（2026-11-11。activity_vision.py）
     本体（GET /api/activity/wanted）が「取って」と言う間だけ＝小窓のタイマーが動いている間（段階が記録だけ・本番）と、
     評価の画面でラベルを選んでいる間だけ、約2秒ごとに人の姿勢・手・スマホらしい物の数値を取り、約10秒ごとに
     POST /api/activity/samples へ送る。画像は保存も送信もしない。判定そのものは本体（services/activity.py）
  3. カメラの映り方の確認（画面の その他 › 在席判定 › 「カメラの映り方を確かめる」）
     画面が開いている間だけ（本体の印を約1秒ごとに見る）、約3枚/秒で幅480・品質70の JPEG と顔の枠を本体へ送る。
     本体はメモリにだけ置いて画面に見せる（保存しない）。
  カメラの画像はどれも保存しない（時刻入り静止画を logs/webcam/ に保存する機能は 2026-11-19 に廃止。依頼者の決定）。

顔検出
  - OpenCV の YuNet（cv2.FaceDetectorYN）。モデル models/face_detection_yunet_2023mar.onnx（OpenCV Zoo・MIT。
    取得元と SHA256 は下の MODEL_URL / MODEL_SHA256。読み込む前にハッシュを確かめる）。横顔・うつむきにも強い
  - モデルが無い・壊れている・この OpenCV に FaceDetectorYN が無いときは Haar（正面 alt2・横顔の左右・上半身）

監視する時間は本体が決める（GET /api/presence/config の camera_ok / monitor）：
  07:00〜21:00 のうち、授業と面接などの特例・カメラ停止の時間を除いた時間（＋習慣の時間帯・タイマーの計測中）。
  それ以外はカメラを閉じる（ランプも消える）。

起動：launcher.py / ensure_workers.py が venv の pythonw で起こす（blocker 等と同じ）。
必要なパッケージ：backend/venv に opencv-python の 4 系
（`backend\\venv\\Scripts\\python.exe -m pip install "opencv-python<5"`。5 系は顔検出 CascadeClassifier が無い）。
無ければ logs/webcam.log に1行書いて、10分ごとに再確認するだけ（カメラは開かない）。
本体との連絡は appctl.api_get / api_post（接続先は runtime.json の番号）。ログは logs/webcam.log（大きくなったら回す）。
"""
import os

# numpy（の行列計算の OpenBLAS）は、読み込んだときに論理コアの数だけ計算用のスレッドと作業用のメモリを用意する
# （この PC では +約480MB の Private メモリ・+15 スレッド。2026-11-26 に計測）。ここで使う行列はどれも小さく（姿勢の点 39×2 など）
# 1スレッドで足りる。numpy を読み込む前（activity_vision・cv2 より前）に1にする。1にしても判定の数値・時間は同じだった
# （作り物の画像で顔検出・姿勢・スマホらしい物の数値を比べて一致、1回の判定は約130ms のまま）。環境変数で決めてあればそれを使う
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import base64  # noqa: E402
import hashlib  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import appctl  # noqa: E402

try:
    import activity_vision   # 勉強ではない状態の判定に使う数値（numpy が要る。無ければその判定だけしない）
except ImportError:
    activity_vision = None

try:
    import winapi   # キーボード・マウスの無操作の秒数（Windows の API）
except Exception:   # Windows 以外・読み込めないとき（無操作の秒数は送らない）
    winapi = None

policy = appctl.import_policy()   # 在席の判定の定数（backend/app/policy.py。本体と共通）

api_get = appctl.api_get
api_post = appctl.api_post

CONFIG_EVERY = 20       # 設定・監視可否を聞く間隔（秒）
SAMPLE_SEC = policy.PRESENCE_SAMPLE_SEC   # 顔検出の間隔（秒）
SEND_EVERY = 10         # サンプルをまとめて送る間隔（秒）
KEEP_UNSENT = 30        # 送れなかったサンプルを持っておく数（本体は 60 秒より古いものを受け取らない）
# カメラ番号：設定（その他 › 在席判定・カメラ の camera_index、既定 0）で選ぶ。
# 環境変数 FC_CAMERA_INDEX があればそちらを優先する（起動時の一時的な切り替え用）
ENV_CAMERA_INDEX = os.environ.get("FC_CAMERA_INDEX", "").strip()
SCAN_MAX_INDEX = 4      # 「カメラを確認」で index 0〜4 を試す
DETECT_WIDTH = policy.PRESENCE_DETECT_WIDTH   # 判定用に縮小する幅（軽くするため。顔の中心もこの幅の画像の上の px）
PREVIEW_POLL_SEC = 1.0  # 映り方の確認を始めたかを本体に聞く間隔
PREVIEW_FPS = 3
PREVIEW_WIDTH = 480
PREVIEW_QUALITY = 70
ACTIVITY_POLL_SEC = 2.0   # 勉強ではない状態の判定の数値を取るかを本体に聞く間隔
CV_THREADS = 1            # OpenCV の計算に使うスレッド数（判定のモデルが CPU を使いすぎないように）

# 顔検出のモデル（OpenCV Zoo の YuNet 2023mar。MIT License：models/LICENSE-face_detection_yunet.txt）
MODEL_FILE = appctl.DESKTOP_DIR / "models" / "face_detection_yunet_2023mar.onnx"
MODEL_URL = ("https://github.com/opencv/opencv_zoo/raw/f12e12798e8314f7c074a6656816c048dcc95b7a/"
             "models/face_detection_yunet/face_detection_yunet_2023mar.onnx")
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
YUNET_MIN_SCORE = 0.3   # この確からしさ以上の候補を返す（在席とみなす基準は本体：presence_thresholds）
HAAR_SCORES = {"frontal": 1.0, "profile": 0.9, "upperbody": 0.65}   # Haar には確からしさが無いので種類で決める


_logger = appctl.get_logger("webcam", "webcam.log")


def log(msg: str) -> None:
    _logger.info(msg)


PIP_HINT = 'backend\\venv\\Scripts\\python.exe -m pip install "opencv-python<5"'


def _import_cv2():
    try:
        import cv2  # noqa: F401
    except Exception as e:  # ImportError など
        log(f"opencv-python が見つかりません（{PIP_HINT}）: {e}")
        return None
    if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
        # opencv-python 5 系は顔検出（Haar cascade）が本体から外れている → 4 系を入れ直す
        log(f"この opencv-python（{getattr(cv2, '__version__', '?')}）には顔検出 CascadeClassifier がありません。"
            f"4 系を入れてください（{PIP_HINT}）")
        return None
    return cv2


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def model_ok(path: Path = MODEL_FILE, sha256: str = MODEL_SHA256) -> bool:
    """モデルのファイルがあり、ハッシュが記録と同じか（違えば使わない＝Haar に切り替える）"""
    try:
        return path.is_file() and file_sha256(path) == sha256
    except OSError as e:
        log(f"顔検出のモデルを読めません: {e}")
        return False


class Detector:
    """顔検出。detect(小さくした BGR 画像) → [(x, y, w, h, 確からしさ)]（その画像の上の px）"""

    def __init__(self, cv2, model_path: Path = MODEL_FILE, sha256: str = MODEL_SHA256):
        self.cv2 = cv2
        self.yunet = None
        self.haar: dict = {}
        self.name = ""
        if hasattr(cv2, "FaceDetectorYN") and model_ok(Path(model_path), sha256):
            try:
                self.yunet = cv2.FaceDetectorYN.create(str(model_path), "", (DETECT_WIDTH, DETECT_WIDTH * 3 // 4),
                                                       YUNET_MIN_SCORE, 0.3, 5000)
                self.name = "yunet"
            except Exception as e:
                log(f"YuNet を読み込めません（Haar を使います）: {type(e).__name__}: {e}")
                self.yunet = None
        elif not Path(model_path).is_file():
            log(f"顔検出のモデルがありません（Haar を使います）: {model_path}")
        else:
            log(f"顔検出のモデルのハッシュが違うか、この OpenCV に FaceDetectorYN がありません（Haar を使います）: {model_path}")
        if self.yunet is None:
            base = Path(cv2.data.haarcascades)
            for key, fname in (("frontal", "haarcascade_frontalface_alt2.xml"),
                               ("profile", "haarcascade_profileface.xml"),
                               ("upperbody", "haarcascade_upperbody.xml")):
                c = cv2.CascadeClassifier(str(base / fname))
                if c.empty():
                    raise RuntimeError(f"顔検出モデルが読めません: {base / fname}")
                self.haar[key] = c
            self.name = "haar"

    def detect(self, small) -> list[tuple[float, float, float, float, float]]:
        cv2 = self.cv2
        h, w = small.shape[:2]
        if self.yunet is not None:
            self.yunet.setInputSize((w, h))
            _ok, faces = self.yunet.detect(small)
            if faces is None:
                return []
            return [(float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[14])) for f in faces]
        gray = cv2.equalizeHist(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        out = []
        for x, y, fw, fh in self._haar(gray, "frontal", (30, 30)):
            out.append((x, y, fw, fh, HAAR_SCORES["frontal"]))
        if not out:   # 正面が見つからないときだけ横顔（左向き・反転して右向き）と上半身
            for x, y, fw, fh in self._haar(gray, "profile", (30, 30)):
                out.append((x, y, fw, fh, HAAR_SCORES["profile"]))
            flipped = cv2.flip(gray, 1)
            for x, y, fw, fh in self._haar(flipped, "profile", (30, 30)):
                out.append((w - x - fw, y, fw, fh, HAAR_SCORES["profile"]))
        if not out:
            for x, y, fw, fh in self._haar(gray, "upperbody", (60, 60)):
                out.append((x, y, fw, fh, HAAR_SCORES["upperbody"]))
        return out

    def _haar(self, gray, key, min_size):
        found = self.haar[key].detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=min_size)
        return [] if found is None else [tuple(float(v) for v in f) for f in found]


def shrink(cv2, frame, width: int):
    """幅 width に縮めた画像と倍率（元の幅が小さければそのまま）"""
    h, w = frame.shape[:2]
    scale = width / float(w) if w > width else 1.0
    small = cv2.resize(frame, (int(w * scale), int(h * scale))) if scale != 1.0 else frame
    return small, scale


def frame_brightness(cv2, frame) -> float:
    """フレームの平均輝度（0〜255）。真っ暗（カバー・仮想カメラ）の検知用"""
    try:
        return float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean())
    except Exception:
        try:
            return float(frame.mean())
        except Exception:
            return -1.0


def make_sample(ts: float, faces: list, brightness: float, idle_sec: float | None, detector: str) -> dict:
    """本体に送る1つのサンプル。顔の中心はいちばん確からしい顔のもの（判定用の画像の上の px）"""
    best = max(faces, key=lambda f: f[4]) if faces else None
    return {"ts": round(ts, 3), "score": round(best[4], 3) if best else 0.0, "faces": len(faces),
            "brightness": round(brightness, 1) if brightness >= 0 else None,
            "cx": round(best[0] + best[2] / 2, 2) if best else None,
            "cy": round(best[1] + best[3] / 2, 2) if best else None,
            "idle_sec": None if idle_sec is None else round(float(idle_sec), 1), "detector": detector}


def preview_payload(cv2, frame, faces: list, scale: float, brightness: float, detector: str) -> dict:
    """映り方の確認の1枚：幅 PREVIEW_WIDTH の JPEG（品質 PREVIEW_QUALITY）と、顔の枠（画像に対する割合）"""
    img, _ = shrink(cv2, frame, PREVIEW_WIDTH)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), PREVIEW_QUALITY])
    if not ok:
        raise RuntimeError("JPEG にできません")
    fh, fw = frame.shape[:2]
    out_faces = []
    for x, y, w, h, s in faces:   # 判定用の画像（scale 倍）の px → 元の画像の割合
        out_faces.append({"x": x / scale / fw, "y": y / scale / fh, "w": w / scale / fw, "h": h / scale / fh,
                          "score": round(float(s), 3)})
    return {"jpeg_b64": base64.b64encode(buf.tobytes()).decode("ascii"),
            "width": int(img.shape[1]), "height": int(img.shape[0]), "faces": out_faces,
            "brightness": round(brightness, 1) if brightness >= 0 else None, "detector": detector}


class SampleBuffer:
    """サンプルをためて SEND_EVERY 秒ごとに送る。送れなかった分は KEEP_UNSENT 個まで持っておく"""

    def __init__(self):
        self.items: list[dict] = []
        self.first_at = 0.0

    def add(self, sample: dict, now: float) -> None:
        if not self.items:
            self.first_at = now
        self.items.append(sample)
        del self.items[:-KEEP_UNSENT]

    def due(self, now: float) -> bool:
        return bool(self.items) and now - self.first_at >= SEND_EVERY

    def take(self) -> list[dict]:
        out, self.items = self.items, []
        return out

    def put_back(self, items: list[dict], now: float) -> None:
        self.items = (items + self.items)[-KEEP_UNSENT:]
        self.first_at = now


class Secret:
    """本体の合言葉（backend/data/worker_secret.txt）。本体が 403 を返したら読み直す（本体を再起動すると変わるため）"""

    def __init__(self, reader=appctl.read_worker_secret):
        self.reader = reader
        self.value = ""

    def headers(self) -> dict:
        if not self.value:
            self.value = self.reader()
        return {appctl.WORKER_SECRET_HEADER: self.value}

    def forget(self) -> None:
        self.value = ""


def send(path: str, body, secret: Secret, method: str = "POST"):
    """合言葉を付けて送る。403（合言葉が古い）なら読み直して1回だけ送り直す"""
    for attempt in (0, 1):
        try:
            if method == "GET":
                return api_get(path, headers=secret.headers())
            return api_post(path, body, headers=secret.headers())
        except appctl.ApiError as e:
            if e.status == 403 and attempt == 0:
                secret.forget()
                continue
            raise


def idle_now() -> float | None:
    """キーボード・マウスの操作が無かった秒数（取れなければ None）"""
    if winapi is None:
        return None
    try:
        return float(winapi.idle_seconds())
    except Exception:
        return None


class Camera:
    """カメラを必要なときだけ開く（閉じている間はランプも消える）"""

    def __init__(self, cv2, index: int = 0):
        self.cv2 = cv2
        self.cap = None
        self.index = index
        self.detector = Detector(cv2)
        log(f"顔検出：{self.detector.name}")

    def open(self) -> bool:
        if self.cap is not None and self.cap.isOpened():
            return True
        cv2 = self.cv2
        # Windows では CAP_DSHOW の方が起動が速く、固まりにくい
        backend = getattr(cv2, "CAP_DSHOW", 0) if os.name == "nt" else 0
        self.cap = cv2.VideoCapture(self.index, backend) if backend else cv2.VideoCapture(self.index)
        if not self.cap.isOpened():
            self.cap.release()
            self.cap = None
            return False
        try:
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # 古いフレームをためない
        except Exception as e:   # 対応していないカメラもある（そのまま使う）
            log(f"バッファの大きさを変えられません（そのまま使います）: {type(e).__name__}: {e}")
        # 開いた直後は自動露出が効く前の暗いフレームが来るので、1.5秒ぶん読み捨てる
        t = time.time()
        while time.time() - t < 1.5:
            self.cap.grab()
        return True

    def info(self) -> dict:
        if self.cap is None:
            return {}
        cv2 = self.cv2
        try:
            return {"width": int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                    "height": int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                    "backend": str(self.cap.getBackendName())}
        except Exception:
            return {}

    def set_index(self, index: int) -> None:
        """カメラ番号が変わったら閉じて、次の grab で開き直す"""
        index = int(index)
        if index != self.index:
            self.close()
            self.index = index
            log(f"カメラ番号を {index} にしました")

    def scan(self, max_index: int = SCAN_MAX_INDEX) -> list[dict]:
        """index 0〜max_index のうち開けたカメラの一覧（番号・解像度・バックエンド）。
        いま使っているカメラは一度閉じる（Windows は同じカメラを2つ開けないため）"""
        cv2 = self.cv2
        self.close()
        backend = getattr(cv2, "CAP_DSHOW", 0) if os.name == "nt" else 0
        found = []
        for i in range(0, max_index + 1):
            cap = None
            try:
                cap = cv2.VideoCapture(i, backend) if backend else cv2.VideoCapture(i)
                if cap.isOpened():
                    ok, _ = cap.read()
                    if ok:
                        found.append({"index": i,
                                      "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                                      "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                                      "backend": str(cap.getBackendName())})
            except Exception as e:
                log(f"カメラ index={i} の確認でエラー: {type(e).__name__}: {e}")
            finally:
                try:
                    if cap is not None:
                        cap.release()
                except Exception as e:
                    log(f"カメラ index={i} を閉じられません: {type(e).__name__}: {e}")
        return found

    def close(self) -> None:
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception as e:
                log(f"カメラを閉じられません: {type(e).__name__}: {e}")
            self.cap = None

    def grab(self):
        """最新の1フレームを読む（取れなければ None）。たまっていた古いフレームを捨ててから読む"""
        if not self.open():
            return None
        for _ in range(2):
            self.cap.grab()
        ok, frame = self.cap.read()
        if not ok or frame is None:
            self.close()
            return None
        return frame

    def analyze(self, frame) -> dict:
        """1フレームを調べる {small, scale, brightness, faces}（faces は判定用の画像の上の px）"""
        small, scale = shrink(self.cv2, frame, DETECT_WIDTH)
        return {"scale": scale, "brightness": frame_brightness(self.cv2, frame),
                "faces": self.detector.detect(small)}

def camera_check(cam: Camera, secret: Secret) -> None:
    """画面の「カメラを確認」：1回だけ撮って明るさ・顔の数・解像度を報告する（監視時間外でも動く）"""
    result = {"ok": False, "error": "", "faces": 0, "brightness": None, "index": cam.index, "found": [],
              "detector": cam.detector.name}
    try:
        result["found"] = cam.scan()
        frame = cam.grab()
        if frame is None:
            result["error"] = f"カメラを開けません（index={cam.index}）"
        else:
            a = cam.analyze(frame)
            best = max((f[4] for f in a["faces"]), default=0.0)
            result.update({"ok": True, "faces": len(a["faces"]), "score": round(best, 3),
                           "brightness": round(a["brightness"], 1), **cam.info()})
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
    try:
        send("/api/presence/camera_result", result, secret)
    except Exception as e:
        log(f"カメラ確認の報告に失敗: {type(e).__name__}: {e}")
    log(f"カメラ確認: {result}")


class ActivitySampler:
    """勉強ではない状態の判定に使う数値（activity_vision）。モデルは初めて要るときに読み込む（読み込めなければ二度と試さない）"""

    def __init__(self, cv2):
        self.cv2 = cv2
        self.analyzer = None
        self.failed = activity_vision is None
        if self.failed:
            log("activity_vision を読み込めません（勉強ではない状態の判定はしません）")
        self.buf = SampleBuffer()

    def ready(self) -> bool:
        if self.analyzer is None and not self.failed:
            t = time.perf_counter()
            self.analyzer = activity_vision.Analyzer(self.cv2, log=log)
            if not self.analyzer.ok:
                self.failed = True
            else:
                log(f"判定用のモデルを読み込みました（{(time.perf_counter() - t) * 1000:.0f}ms）")
        return self.analyzer is not None and self.analyzer.ok

    def sample(self, frame, a: dict, ts: float, idle_sec, want: dict) -> dict | None:
        """1枚 → 本体へ送る数値（ts つき）。モデルが使えなければ None"""
        if not self.ready():
            return None
        best = max(a["faces"], key=lambda f: f[4]) if a["faces"] else None
        f = self.analyzer.analyze(frame, best, a["scale"], idle_sec, bool(want.get("full")),
                                  want.get("base_pitch"), want.get("rules") or {})
        f.pop("phone_checked", None)
        out = {"ts": round(ts, 3)}
        for k, v in f.items():
            out[k] = v if v is None or isinstance(v, bool) else (int(v) if k == "hands" else float(v))
        return out


def _wait_for_cv2():
    """OpenCV を読み込む。入っていないときは10分ごとに再確認（ensure_workers が起こし直しても静かに待つ）"""
    cv2 = _import_cv2()
    while cv2 is None:
        time.sleep(600)
        cv2 = _import_cv2()
    try:
        cv2.setNumThreads(CV_THREADS)
    except Exception as e:
        log(f"OpenCV のスレッド数を変えられません（そのまま使います）: {type(e).__name__}: {e}")
    return cv2


class Worker:
    """main の1回分（step）と、回をまたいで覚えておくこと（最後に聞いた・撮った時刻、続けて失敗したときの記録の印）"""

    def __init__(self, cv2):
        self.cv2 = cv2
        self.act = ActivitySampler(cv2)
        self.act_want: dict = {}
        self.cam = Camera(cv2, int(ENV_CAMERA_INDEX) if ENV_CAMERA_INDEX.isdigit() else 0)
        if ENV_CAMERA_INDEX:
            log(f"環境変数 FC_CAMERA_INDEX={ENV_CAMERA_INDEX} を優先します（設定の camera_index は無視）")
        self.secret = Secret()
        self.buf = SampleBuffer()
        self.cfg = None
        self.last_cfg = self.last_sample = self.last_preview_poll = self.last_preview = 0.0
        self.last_act_poll = self.last_act = 0.0
        self.preview_on = False
        self.cam_fail_logged = self.cfg_fail_logged = self.send_fail_logged = False
        self.bad_index_logged = None

    def step(self) -> float:
        """1回分。次の回まで待つ秒数を返す"""
        now_ts = time.time()
        self._read_config(now_ts)
        if not self.cfg:
            self.cam.close()
            return 5
        self._apply_camera_index()
        want_presence = bool(self.cfg.get("monitor"))
        self._poll_preview(now_ts)
        want_activity = self._poll_activity(now_ts)
        if (self.cfg.get("camera") or {}).get("test_pending"):
            self.cfg["camera"]["test_pending"] = False
            camera_check(self.cam, self.secret)
            if not (want_presence or self.preview_on or want_activity):
                self.cam.close()
        self._flush(now_ts, want_presence, want_activity)
        if not (want_presence or self.preview_on or want_activity):
            self.cam.close()
            return 1
        need_sample = want_presence and now_ts - self.last_sample >= SAMPLE_SEC
        need_activity = (want_activity
                         and now_ts - self.last_act >= float(self.act_want.get("sample_sec") or SAMPLE_SEC))
        need_preview = self.preview_on and now_ts - self.last_preview >= 1.0 / PREVIEW_FPS
        if not (need_sample or need_preview or need_activity):
            return 0.05
        frame = self.cam.grab()
        if frame is None:
            self._camera_failed(now_ts, need_preview)
            return 2 if self.preview_on else 15
        self.cam_fail_logged = False
        a = None
        try:
            a = self.cam.analyze(frame)
        except Exception as e:
            log(f"顔検出に失敗: {type(e).__name__}: {e}")
        if need_sample:
            self.last_sample = now_ts
            if a is not None:
                self.buf.add(make_sample(now_ts, a["faces"], a["brightness"], idle_now(), self.cam.detector.name),
                             now_ts)
        if need_activity:
            self.last_act = now_ts
            if a is not None:
                self._sample_activity(frame, a, now_ts)
        if need_preview and a is not None:
            self.last_preview = now_ts
            self._send_preview(frame, a)
        return 0.05

    def _read_config(self, now_ts: float) -> None:
        """設定・監視可否（CONFIG_EVERY 秒ごと。読めなかった次の回はすぐ読み直す）"""
        if now_ts - self.last_cfg >= CONFIG_EVERY or self.cfg is None:
            try:
                self.cfg = api_get("/api/presence/config")
                self.cfg_fail_logged = False
            except Exception as e:   # 本体未起動など：カメラを閉じて待つ（ログは続けて失敗した最初の1回だけ）
                if not self.cfg_fail_logged:
                    log(f"本体から設定を読めません（カメラを閉じて待ちます）: {type(e).__name__}: {e}")
                    self.cfg_fail_logged = True
                self.cfg = None
            self.last_cfg = now_ts

    def _apply_camera_index(self) -> None:
        if ENV_CAMERA_INDEX:
            return
        try:
            self.cam.set_index(int(self.cfg.get("camera_index") or 0))
        except (TypeError, ValueError):
            if self.cfg.get("camera_index") != self.bad_index_logged:
                self.bad_index_logged = self.cfg.get("camera_index")
                log(f"camera_index の値が読めません（前の番号のまま）: {self.bad_index_logged!r}")

    def _poll_preview(self, now_ts: float) -> None:
        """映り方の確認：画面が開いている間だけ（本体の印を約1秒ごとに見る）"""
        if now_ts - self.last_preview_poll >= PREVIEW_POLL_SEC:
            self.last_preview_poll = now_ts
            try:
                wanted = send("/api/presence/preview/wanted", None, self.secret, method="GET") or {}
                self.preview_on = bool(wanted.get("active"))
            except Exception:
                self.preview_on = False

    def _poll_activity(self, now_ts: float) -> bool:
        """勉強ではない状態の判定：小窓のタイマーの間・評価の間だけ（カメラを使ってよい時間のときだけ聞く）"""
        if not self.cfg.get("camera_ok") or self.act.failed:
            self.act_want = {}
        elif now_ts - self.last_act_poll >= ACTIVITY_POLL_SEC:
            self.last_act_poll = now_ts
            try:
                self.act_want = send("/api/activity/wanted", None, self.secret, method="GET") or {}
            except Exception:
                self.act_want = {}
        return bool(self.act_want.get("active"))

    def _flush(self, now_ts: float, want_presence: bool, want_activity: bool) -> None:
        """たまった数値・サンプルを送る（SEND_EVERY 秒ごと。取らなくなったら残りをすぐ）。送れなければ次にまとめて送る"""
        if self.act.buf.due(now_ts) or (self.act.buf.items and not want_activity):
            items = self.act.buf.take()
            try:
                send("/api/activity/samples", {"samples": items}, self.secret)
            except Exception as e:
                self.act.buf.put_back(items, now_ts)
                if not self.send_fail_logged:
                    log(f"判定の数値を送れません（次にまとめて送ります）: {type(e).__name__}: {e}")
                    self.send_fail_logged = True
        if self.buf.due(now_ts) or (self.buf.items and not want_presence):
            items = self.buf.take()
            try:
                send("/api/presence/ping", {"samples": items}, self.secret)
                self.send_fail_logged = False
            except Exception as e:
                self.buf.put_back(items, now_ts)
                if not self.send_fail_logged:
                    log(f"在席のサンプルを送れません（次にまとめて送ります）: {type(e).__name__}: {e}")
                    self.send_fail_logged = True

    def _camera_failed(self, now_ts: float, need_preview: bool) -> None:
        if not self.cam_fail_logged:
            log(f"カメラを開けません（index={self.cam.index}。他のアプリが使用中か、接続を確認）")
            self.cam_fail_logged = True
        if need_preview:
            self.last_preview = now_ts
            try:
                send("/api/presence/preview/frame", {"error": f"カメラを開けません（番号 {self.cam.index}）"}, self.secret)
            except Exception as e:
                log(f"映り方の確認の報告に失敗: {type(e).__name__}: {e}")

    def _sample_activity(self, frame, a: dict, now_ts: float) -> None:
        try:
            item = self.act.sample(frame, a, now_ts, idle_now(), self.act_want)
            if item is not None:
                self.act.buf.add(item, now_ts)
        except Exception as e:
            log(f"判定の数値を取れません: {type(e).__name__}: {e}")

    def _send_preview(self, frame, a: dict) -> None:
        try:
            send("/api/presence/preview/frame",
                 preview_payload(self.cv2, frame, a["faces"], a["scale"], a["brightness"], self.cam.detector.name),
                 self.secret)
        except appctl.ApiError as e:
            if e.status == 409:
                self.preview_on = False   # 画面が閉じられた・2分たった
            else:
                log(f"映り方の確認の画像を送れません: {e}")
        except Exception as e:
            log(f"映り方の確認の画像を送れません: {type(e).__name__}: {e}")


def main() -> None:
    log(f"webcam_worker 開始: {sys.executable}")
    worker = Worker(_wait_for_cv2())
    while True:
        time.sleep(worker.step())

if __name__ == "__main__":
    try:
        main()
    except Exception:
        _logger.exception("webcam_worker エラー")
        raise
