"""スマホ・iPad から Tailscale（本人の端末だけの私的なネットワーク）経由で使うときの、接続の見分けと許可（2026-11-08）。

道すじ：iPhone → Tailscale Serve（PC の tailscaled。https://<PC の名前>.<tailnet>.ts.net）→ 画面（Vite :5173）→ 本体（proxy）。
本体はいつも 127.0.0.1 で待ち受け、LAN には開かない。Tailscale Funnel（インターネットへの公開）は使わない。

見分け方（is_remote）：
  宛先のホスト名が 127.0.0.1 / localhost 以外、または Tailscale・中継の見出し（Tailscale-User-Login・X-Forwarded-For など）が
  付いていれば「遠く（スマホ）」。PC の中のブラウザ・小窓・ワーカーはこれらを付けない。
  ※見出しを偽って「遠く」を名乗っても、できることが減るだけ（遠くは PC より狭い）

遠くからの要求を通す条件（check）：
  1. 設定 remote_enabled が true（既定は false）
  2. 宛先のホスト名が remote_host（PC の Tailscale の名前）と同じ（Tailscale が宛先を書き換えた場合の 127.0.0.1 / localhost も可）
  3. Funnel の印の見出しが無い。Funnel の要求には本人の見出しが付かない（Tailscale の公式の説明）ので、4 でも止まる
  4. 見出し Tailscale-User-Login（Serve が付け、利用者が送った同じ名前の見出しは Serve が消す）が remote_allowed_login と同じ
  5. 遠くから使える操作だけ（REMOTE_WRITE_PATHS）。読むだけ（GET）も、秘密・内部の受け口（REMOTE_BLOCKED_GET）は断る
  どれかを満たさなければ 403。PC の中からの要求の扱いは今までと同じ

遠くからできないこと：設定の変更・秘密の読み出し・制限の解除の申請・やることの完了／削除・記録の書き換えなど、
REMOTE_WRITE_PATHS に無いものすべて。習慣（解放の条件に入るもの）の計測を遠くから始めることもできない（remote_api.start）
"""
import logging
import threading
import time
from collections.abc import Mapping
from urllib.parse import urlsplit

from fastapi import HTTPException

from . import crud
from .database import SessionLocal

logger = logging.getLogger(__name__)

LOCAL_HOSTS = ("127.0.0.1", "localhost")

# 設定のキー（/api/settings からは書けない：gate_api.PROTECTED_SETTING_KEYS。書くのは remote_api.set_config だけ）
KEY_ENABLED = "remote_enabled"
KEY_HOST = "remote_host"             # 例 "desktop-abc.tail1234.ts.net"
KEY_LOGIN = "remote_allowed_login"   # 例 "someone@gmail.com"（Tailscale にログインしたアカウント）
REMOTE_SETTING_KEYS = (KEY_ENABLED, KEY_HOST, KEY_LOGIN)

LOGIN_HEADER = "tailscale-user-login"
# 付いていれば「遠く」とみなす見出し（Tailscale Serve・一般的な中継が付ける）
REMOTE_MARK_HEADERS = (LOGIN_HEADER, "tailscale-user-name", "tailscale-user-profile-pic", "tailscale-app-capabilities",
                       "tailscale-funnel-request", "tailscale-ingress-target",
                       "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded")
# Funnel（インターネットからの要求）の印。付いていたら必ず断る
FUNNEL_HEADERS = ("tailscale-funnel-request", "tailscale-ingress-target")

# 遠くから使える書き込み（BACKLOG G：タイマーの開始・停止、ルーレット、起床・就寝の記録）
REMOTE_WRITE_PATHS = frozenset({
    "/api/remote/start",     # 小窓のタイマーを始める（習慣は断る）
    "/api/widget/stop",      # 小窓のタイマーを止めて記録（減らす方向なのでそのまま）
    "/api/roulette/roll",    # ルーレットを回す（候補を出すだけ。集中モードは始めない）
    "/api/remote/wake",      # 起きた時刻
    "/api/remote/sleep",     # 寝た時刻
})
# 遠くからは読ませないもの（秘密・内部用・カメラの画像）
REMOTE_BLOCKED_GET_PREFIXES = (
    "/api/widget/command",         # 小窓が受け取る指示（読むと消える）
    "/api/money/backup/export",    # 家計の丸ごとの書き出し
    "/api/webcam/", "/webcam/",    # カメラの静止画（2026-11-19 に機能ごと廃止。同じ道を作り直しても遠くから読めないよう断ったまま）
    "/api/presence/preview/",      # カメラの映り方の確認（いまのカメラの画像。PC の中からだけ）
    "/docs", "/redoc", "/openapi.json",
)

CONFIG_TTL_SEC = 5   # 設定を読み直す間隔（要求のたびに DB を読まない）
_cache_lock = threading.Lock()
_cache: dict = {"at": -1e9, "cfg": None}


def hostname_of(host_header: str) -> str:
    """Host 見出しからホスト名だけ（小文字・番号なし）。読めなければ空"""
    try:
        return (urlsplit("//" + (host_header or "").strip()).hostname or "").lower()
    except ValueError:
        return ""


def _h(headers: Mapping, name: str) -> str:
    return str(headers.get(name) or "").strip()


def is_remote(host_header: str, headers: Mapping) -> bool:
    """この要求が PC の外（Tailscale など）から中継されてきたものか。headers は小文字の名前で引ける Mapping"""
    if hostname_of(host_header) not in LOCAL_HOSTS:
        return True
    # 画面のオリジンが PC の外（https://<名前>.ts.net）のページからの要求も「遠く」（宛先を書き換える中継でも見分ける）
    origin = _h(headers, "origin")
    if origin and origin != "null" and hostname_of(urlsplit(origin).netloc if "//" in origin else origin) not in LOCAL_HOSTS:
        return True
    return any(headers.get(h) is not None for h in REMOTE_MARK_HEADERS)


def normalize_login(login) -> str:
    return str(login or "").strip().casefold()


def normalize_host(host) -> str:
    """設定の remote_host をそろえる（"https://" や末尾の "." "/" を外し、小文字に）"""
    h = str(host or "").strip().lower()
    for p in ("https://", "http://"):
        if h.startswith(p):
            h = h[len(p):]
    return h.split("/")[0].rstrip(".")


def config_from_settings(settings: Mapping) -> dict:
    return {"enabled": bool(settings.get(KEY_ENABLED)),
            "host": normalize_host(settings.get(KEY_HOST)),
            "login": normalize_login(settings.get(KEY_LOGIN))}


def _read_config() -> dict:
    with SessionLocal() as db:
        return config_from_settings({k: crud.get_setting(db, k) for k in REMOTE_SETTING_KEYS})


def load_config() -> dict:
    """今の設定（数秒ごとに読み直す）。読めなければ「オフ」（遠くからは使えない＝安全側）"""
    now = time.monotonic()
    with _cache_lock:
        if _cache["cfg"] is not None and now - _cache["at"] <= CONFIG_TTL_SEC:
            return _cache["cfg"]
    try:
        cfg = _read_config()
    except Exception:
        logger.exception("スマホからの接続の設定を読めません（オフとして扱います）")
        cfg = {"enabled": False, "host": "", "login": ""}
    with _cache_lock:
        _cache.update(at=now, cfg=cfg)
    return cfg


def forget_config() -> None:
    """設定を変えた直後に読み直させる"""
    with _cache_lock:
        _cache.update(at=-1e9, cfg=None)


def remote_origin(cfg: dict | None = None) -> str | None:
    """書き込みを受け付ける遠くの Origin（"https://<名前>:443"）。オフ・名前が未設定なら None"""
    cfg = cfg if cfg is not None else load_config()
    if not cfg.get("enabled") or not cfg.get("host"):
        return None
    return f"https://{cfg['host']}:443"


def check(method: str, path: str, host_header: str, headers: Mapping, cfg: dict | None = None) -> tuple[int, str] | None:
    """遠くからの要求を通してよいか。よければ None、だめなら (状態コード, 理由)。PC の中からの要求はいつも None"""
    if not is_remote(host_header, headers):
        return None
    cfg = cfg if cfg is not None else load_config()
    if not cfg.get("enabled"):
        return 403, "スマホからの接続はオフです（PC の 設定 › スマホから使う でオンにしてください）"
    host = hostname_of(host_header)
    if host not in LOCAL_HOSTS and (not cfg.get("host") or host != cfg["host"]):
        return 403, "この名前での接続は受け付けません"
    if any(headers.get(h) is not None for h in FUNNEL_HEADERS):
        return 403, "インターネットからの接続（Funnel）は受け付けません"
    login = normalize_login(_h(headers, LOGIN_HEADER))
    if not login or not cfg.get("login") or login != cfg["login"]:
        return 403, "このアカウントからの接続は許可されていません"
    if method in ("GET", "HEAD"):
        if any(path == p.rstrip("/") or path.startswith(p) for p in REMOTE_BLOCKED_GET_PREFIXES):
            return 403, "スマホからは開けません（PC で開いてください）"
        return None
    if method == "OPTIONS":
        return None
    if path not in REMOTE_WRITE_PATHS:
        return 403, "スマホからはこの操作はできません（PC で操作してください）"
    return None


def request_is_remote(request) -> bool:
    """FastAPI の Request から is_remote（API の中で「遠くからなら狭くする」ときに使う）"""
    return is_remote(request.headers.get("host", ""), request.headers)


LOCAL_ONLY_DETAIL = "PC の中からだけ使えます（スマホからは使えません）"


def require_local(request, detail: str = LOCAL_ONLY_DETAIL) -> None:
    """PC の中からの要求だけ（スマホ・Tailscale 経由は 403。入口の remote_guard を通った本人の要求も断る）"""
    if request_is_remote(request):
        raise HTTPException(status_code=403, detail=detail)
