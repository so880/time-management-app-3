"""起動・停止・ポート・プロセスの共通部品（launcher / ensure_workers / stop_guard / diag / 小窓 / ワーカーが使う）。

ここに集めたもの（以前は各ファイルが別々の書き方で持っていて、判定がずれていた）:
- 場所（ROOT＝アプリのフォルダ・DESKTOP_DIR＝常駐用の desktop/・venv・logs・DB）とワーカーの一覧
- ポート：本体（既定 8000）と画面（Vite。既定 5173）。使われていれば空いている番号を自分で選び、
  選んだ番号を backend/data/runtime.json に書く。他のプログラムはここを読んで接続先を知る
- プロセス：「Life_app のどのプロセスか」の判定と停止（他のアプリは決して止めない）
- 子プロセスの起動（窓を出さない）と、止まっていたら起こす共通の処理（ensure_running）
- SYSTEM として動いているかの判定（is_system）
- ワーカー用の DB 読み取り（読み取り専用）と、制限のルール（backend/app/policy.py）の読み込み（import_policy）
- ログ：ワーカー・起動役はすべて log("<名前>.log", "日本語の1行") で logs/ に書く（本体は logging）

標準ライブラリ＋psutil だけで書く（venv の python と、小窓を動かす python のどちらからも import できるように）。
"""
import json
import logging
import logging.handlers
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import psutil

# PC に常駐するプログラム（このファイル・ワーカー・起動役・小窓）は desktop/ にある。アプリのフォルダはその1つ上
DESKTOP_DIR = Path(__file__).resolve().parent
ROOT = DESKTOP_DIR.parent
BACKEND_DIR = ROOT / "backend"
FRONTEND_DIR = ROOT / "frontend"
VENV_PY = BACKEND_DIR / "venv" / "Scripts" / "python.exe"
VENV_PYW = BACKEND_DIR / "venv" / "Scripts" / "pythonw.exe"
LOGS = ROOT / "logs"
DATA_DIR = BACKEND_DIR / "data"
DB_FILE = DATA_DIR / "focus_cafe.db"
RUNTIME_FILE = DATA_DIR / "runtime.json"
# 📷 ワーカー（webcam_worker）だけが知る合言葉。本体が起動のたびに作り直してここに書き、
# 在席のサンプル・カメラの映り方の画像を受け取るときに確かめる（backend/app/worker_secret.py。docs/SECURITY.md）
WORKER_SECRET_FILE = DATA_DIR / "worker_secret.txt"
WORKER_SECRET_HEADER = "X-FC-Worker-Secret"

APP_ID = "focus-cafe"                 # /api/health が返す名前（他のアプリの :8000 と区別する）
BACKEND_PORTS = range(8000, 8100)     # 8000 が使われていたら 8001… の空きを使う
FRONTEND_PORTS = range(5173, 5200)    # 5173 が使われていたら 5174… の空きを使う

# 制限・記録のワーカー（見守りタスクが1分ごとに起こし直す）
WORKERS = ("blocker.py", "site_blocker.py", "pc_tracker.py", "webcam_worker.py")
LOCK_WORKERS = ("blocker.py", "site_blocker.py")
WIDGET = "quick_widget.py"
# 制限が始まる前のお知らせ（表示だけ。制限ではないので stop_all.bat（ロックだけ）では止めない。all で止める）
NOTICE = "lock_notice.py"

# タスクスケジューラのタスク名（launcher・ensure_workers・diag・scripts\*.bat で同じ名前）
GUARD_TASK = "FocusCafe Guard"                 # 1分ごとに ensure_workers.py
GUARD_LOGON_TASK = "FocusCafe Guard Logon"     # ログオン時に ensure_workers.py（harden_install.bat）
SITE_BLOCKER_TASK = "FocusCafe SiteBlocker"    # ログオン中のユーザーとして site_blocker.py（harden_install.bat）

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ======================= ログ =======================
LOG_MAX_BYTES = 1_000_000      # 1つのログの大きさの上限（超えたら .1 .2 … に回す。log と get_logger で共通）
LOG_BACKUPS = 3


def _rotate(path: Path) -> None:
    """path が上限を超えていたら path.1 → path.2 … と回す（RotatingFileHandler と同じ名前の付け方）。
    Windows では別のプロセスが同じファイルを開いている瞬間は名前を変えられないので、そのときは回さずに
    追記を続ける（次の書き込みでまた試す。ログのために制限の処理を止めない）"""
    try:
        if path.stat().st_size < LOG_MAX_BYTES:
            return
    except OSError:
        return
    try:
        for i in range(LOG_BACKUPS - 1, 0, -1):
            src = path.with_name(f"{path.name}.{i}")
            if src.exists():
                os.replace(src, path.with_name(f"{path.name}.{i + 1}"))
        os.replace(path, path.with_name(f"{path.name}.1"))
    except OSError:
        pass


def log(name: str, msg: str) -> None:
    """logs/<name> に1行追記する（LOG_MAX_BYTES を超えたら回す。失敗しても止まらない：ログが書けないことで
    ワーカーの制限を止めない）"""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        _rotate(LOGS / name)
        with open(LOGS / name, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass   # ログの置き場所が書けないときは、記録をあきらめて処理を続ける（安全側：制限は続く）


def import_policy():
    """制限のルール backend/app/policy.py を読み込んで返す（ワーカー用。標準ライブラリだけのモジュール）。
    backend を import の検索パスに足すのはここだけ"""
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app import policy
    return policy


# ======================= runtime.json（いま使っているポート） =======================
def read_runtime() -> dict:
    try:
        with open(RUNTIME_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_runtime(**changes) -> dict:
    """runtime.json を部分更新する（途中で落ちても壊れたファイルを残さない）"""
    data = read_runtime()
    data.update(changes)
    data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = RUNTIME_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, RUNTIME_FILE)
    except OSError as e:
        log("launcher.log", f"runtime.json を書けません: {e}")
    return data


BOOT_SAME_SEC = 5   # psutil.boot_time は同じ起動でも1秒ほど揺れることがある


def boot_time() -> float | None:
    """PC を起動した時刻（UNIX 秒）。読めなければ None"""
    try:
        return float(psutil.boot_time())
    except (psutil.Error, OSError, ValueError):
        return None


def same_boot(recorded, now_boot: float | None = None) -> bool:
    """記録した起動時刻が今の起動と同じか（どちらかが分からなければ False）"""
    now_boot = boot_time() if now_boot is None else now_boot
    try:
        return now_boot is not None and abs(float(recorded) - now_boot) < BOOT_SAME_SEC
    except (TypeError, ValueError):
        return False


def stopped_by_user(rt: dict | None = None, now_boot: float | None = None) -> bool:
    """stop_all.bat all で本人が止めたままか。止めたのが今の起動の中のときだけ True
    （PC を再起動したら、見守りがいつもどおり全部を起こす。制限のワーカーはこの印に関係なく起こす）"""
    rt = read_runtime() if rt is None else rt
    if not rt.get("stopped_by_user"):
        return False
    if "stopped_boot" in rt:
        return same_boot(rt.get("stopped_boot"), now_boot)
    # 起動時刻を記録する前の形：書いた時刻が今の起動より後なら、今の起動の中で止めた
    now_boot = boot_time() if now_boot is None else now_boot
    try:
        written = time.mktime(time.strptime(str(rt.get("updated")), "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError, OverflowError):
        return True
    return now_boot is None or written >= now_boot


def backend_port() -> int:
    p = read_runtime().get("backend_port")
    return int(p) if isinstance(p, int) and p in BACKEND_PORTS else BACKEND_PORTS[0]


def frontend_port() -> int:
    p = read_runtime().get("frontend_port")
    return int(p) if isinstance(p, int) and p in FRONTEND_PORTS else FRONTEND_PORTS[0]


def backend_url() -> str:
    """本体の URL（小窓・ワーカー・ツールはここを使う。8000 を直接書かない）"""
    return f"http://127.0.0.1:{backend_port()}"


def frontend_url() -> str:
    """画面の URL（ブラウザで開く先）"""
    return f"http://localhost:{frontend_port()}"


# ======================= 本体の生存確認 =======================
def backend_alive(port: int | None = None, timeout: float = 2) -> bool:
    """その番号で「この Life_app の本体」が応答しているか（他のアプリの :8000 は False）"""
    port = port or backend_port()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as r:
            return json.load(r).get("app") == APP_ID
    except Exception:
        return False


# ======================= アプリのタブが開いているか（2026-11-19。2026-12-04 番号・本体の再起動をまたぐ） =======================
# 起動役がブラウザでアプリを開く前に確かめる。タブがもう開いていれば新しく開かず、そのタブに「最新にして」と頼む
# （PC の起動のときに、見守りの launcher auto と start_all.bat の両方がタブを開いて2枚になっていたため）。
# タブは20秒ごとに本体へ知らせる（backend/app/tab_api.py）。裏のタブはブラウザが1分に1回ほどに間引くので2分半まで待つ
TAB_ALIVE_SEC = 150
# 本体を起動したばかりのときは、ブラウザが前回のタブを復元して知らせてくるまで、本体の起動からこの秒数まで待つ
TAB_WAIT_SEC = 25
# 本体を起動し直したばかりで、前の本体がこの PC の起動のあとにタブの知らせを受けていたとき（タブは開いたままのはず）は、
# そのタブが読み直して知らせてくるまでこの秒数まで待つ（裏のタブはブラウザが1分に1回ほどに間引く）
TAB_RESTART_WAIT_SEC = 75


def _tab_usable(st: dict, port: int) -> bool:
    """今の本体に届いた知らせが新しく、今の画面の番号のタブか（番号を送らない前の版のタブは番号を問わない）。
    前の本体が受けた知らせ（before_start）では「開いている」としない（本体を止めている間に閉じたかもしれない）。
    それは待つ長さを延ばすためだけに使う（_tab_wait_sec）"""
    age = st.get("age_sec")
    tab_port = st.get("port")
    return (not st.get("before_start") and isinstance(age, (int, float)) and age <= TAB_ALIVE_SEC
            and (not isinstance(tab_port, int) or tab_port == port))


def _tab_wait_sec(st: dict, wait_sec: float, now_boot: float | None) -> float:
    """待つ長さ：前の本体がこの PC の起動のあと、今の番号のタブから知らせを受けていたなら TAB_RESTART_WAIT_SEC まで延ばす"""
    seen = st.get("seen_wall")
    if (st.get("before_start") and isinstance(seen, (int, float)) and now_boot is not None and seen >= now_boot
            and st.get("port") in (None, frontend_port())):
        return max(wait_sec, TAB_RESTART_WAIT_SEC)
    return wait_sec


def app_tab_open(wait_sec: float = TAB_WAIT_SEC, sleep=time.sleep, restart_wait: bool = True) -> bool:
    """アプリのタブが開いている（最近、今の画面の番号のタブから本体に知らせが来た）か。本体に聞けないときは False（今までどおり開く）。
    画面の番号が変わった（5173 → 5174 など）なら、古い番号のタブではつながらないので開く側（False）。
    restart_wait=False：本体の再起動の直後でも待つ長さを延ばさない（開く直前の確かめ直し）"""
    port = frontend_port()
    now_boot = boot_time()
    limit = None
    tries = 0
    while limit is None or tries < int(limit) + 5:   # 念のための上限（本体の時計がおかしくても待ち続けない）
        tries += 1
        try:
            st = api_get("/api/tab/status", timeout=3)
        except (ApiError, OSError, ValueError):
            return False
        if not isinstance(st, dict):
            return False
        if _tab_usable(st, port):
            return True
        if limit is None:
            limit = _tab_wait_sec(st, wait_sec, now_boot) if restart_wait else wait_sec
        uptime = st.get("uptime_sec")
        if not isinstance(uptime, (int, float)) or uptime >= limit:
            return False
        sleep(1)
    return False


def request_tab_refresh() -> bool:
    """開いているタブに「次に戻ったときに最新の状態に読み直して」と頼む（失敗しても何もしない）"""
    try:
        api_post("/api/tab/refresh", {})
        return True
    except (ApiError, OSError, ValueError):
        return False


# ======================= ポート =======================
def listening_pids(port: int) -> set[int]:
    """その番号で待ち受けているプロセス（IPv4/IPv6 どちらも）"""
    out = set()
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port:
                out.add(c.pid or 0)
    except (psutil.Error, OSError) as e:
        log("launcher.log", f"ポートの使用状況を読めません（{port} 番）: {type(e).__name__}: {e}")
    return out


def port_free(port: int) -> bool:
    """だれも待ち受けておらず、実際に確保できる番号か"""
    if listening_pids(port):
        return False
    for family, addr in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.bind((addr, port))
        except OSError as e:
            if family == socket.AF_INET6 and getattr(e, "errno", None) in (10047, 10049, 97, 99):
                continue   # IPv6 が無い環境
            return False
    return True


def choose_port(ports: range, preferred: int | None = None) -> int:
    """preferred（前回の番号）→ 範囲の先頭から順に、空いている番号を返す"""
    cand = ([preferred] if preferred in ports else []) + [p for p in ports if p != preferred]
    for p in cand:
        if port_free(p):
            return p
    raise RuntimeError(f"空いているポートがありません（{ports.start}〜{ports.stop - 1}）")


# ======================= プロセスの判定 =======================
def _info(p):
    """(cmdline 小文字・区切りは \\, cwd 小文字)。読めなければ None。
    権限が足りず読めないプロセス（SYSTEM・管理者で起動されたもの）は「Life_app のものではない」として数えない。
    そのため、通常の権限の見守りからは SYSTEM が起こした blocker が見えず、もう1つ起こすことがある。
    重複は無害（止める対象が同じ）だが、「動いているはず」と数えて起こさないと制限が外れるので、こちらを選ぶ"""
    try:
        cl = " ".join(p.cmdline()).lower().replace("/", "\\")
        try:
            cwd = (p.cwd() or "").lower().rstrip("\\")
        except (psutil.AccessDenied, OSError):
            cwd = ""
        return cl, cwd
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return None


def _is_script(cl: str, cwd: str, script: str) -> bool:
    """コマンドラインが desktop/ のその .py を動かしているか（"blocker.py" を site_blocker.py と取り違えない）。
    2026-11 のフォルダの整理の前の場所（アプリのフォルダの直下）で動くプロセスは、PC の再起動の後 0 になったので数えない"""
    s = script.lower()
    if str(DESKTOP_DIR / script).lower() in cl:
        return True
    # 相対パスで起動されたもの（作業フォルダが desktop/ なら "blocker.py"、アプリのフォルダなら "desktop\blocker.py"）
    if cwd == str(DESKTOP_DIR).lower():
        return f" {s}" in cl or f"\\{s}" in cl
    return cwd == str(ROOT).lower() and f"{DESKTOP_DIR.name.lower()}\\{s}" in cl


def _is_backend(cl: str, cwd: str) -> bool:
    """本体（fastapi / uvicorn と、その子プロセス）。作業フォルダが backend のものだけ"""
    return cwd == str(BACKEND_DIR).lower() and any(k in cl for k in ("fastapi", "uvicorn", "spawn_main"))


def _is_frontend(cl: str, cwd: str) -> bool:
    """画面（Vite：node と、それを起こした cmd / npm）。frontend フォルダのものだけ"""
    fe = str(FRONTEND_DIR).lower()
    return (cwd == fe or fe in cl) and any(k in cl for k in ("vite", "npm"))


def find(kind: str, name: str | None = None) -> list:
    """kind = "script"（name に .py）／"backend"／"frontend"。見つかったプロセスの一覧。
    自分自身と自分の親（venv の起動役）は含めない"""
    mine = _self_and_parents()
    out = []
    for p in psutil.process_iter():
        if p.pid in mine:
            continue
        inf = _info(p)
        if inf is None:
            continue
        cl, cwd = inf
        if kind == "script" and _is_script(cl, cwd, name):
            out.append(p)
        elif kind == "backend" and _is_backend(cl, cwd):
            out.append(p)
        elif kind == "frontend" and _is_frontend(cl, cwd):
            out.append(p)
    return out


def _self_and_parents() -> set[int]:
    out = {os.getpid()}
    try:
        for par in psutil.Process().parents():
            out.add(par.pid)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return out


def roots(procs: list) -> list:
    """venv の python.exe / pythonw.exe は「起動役」が同じコマンドラインの子を1つ作るので、
    親子で同じものは親だけを数える。古い順に並べる"""
    by_pid = {p.pid: p for p in procs}
    out = []
    for p in procs:
        try:
            par = by_pid.get(p.ppid())
            if par is not None and par.cmdline() == p.cmdline():
                continue
            out.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(out, key=lambda x: _ctime(x))


def _ctime(p) -> float:
    try:
        return p.create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return 0.0


def running(script: str, user_session_only: bool = False) -> bool:
    """その .py が動いているか。user_session_only=True ならセッション0（SYSTEM 側）は数えない"""
    for p in roots(find("script", script)):
        if user_session_only and _session_id(p.pid) == 0:
            continue
        return True
    return False


def _session_id(pid: int) -> int | None:
    """Windows のセッション番号（0＝サービス・SYSTEM 側）。分からなければ None"""
    try:
        import ctypes
        sid = ctypes.c_ulong()
        if ctypes.windll.kernel32.ProcessIdToSessionId(pid, ctypes.byref(sid)):
            return sid.value
    except (OSError, AttributeError, ValueError):
        return None
    return None


def is_system(proc=None) -> bool:
    """このプロセス（または proc）が SYSTEM として動いているか。
    ユーザー名（psutil）が NT AUTHORITY\\SYSTEM か、セッション 0（サービスの場所）なら SYSTEM。
    どちらも分からないときは SYSTEM とみなす（SYSTEM のときにしない処理＝遠隔の再起動などを、
    確かめられないまま行わない。環境変数 USERNAME は偽れる・SYSTEM では「PC名$」になるので使わない）"""
    p = proc or psutil.Process()
    name = None
    try:
        name = (p.username() or "").upper()
    except (psutil.Error, OSError):
        name = None
    if name is not None and (name == "SYSTEM" or name.endswith("\\SYSTEM")):
        return True
    sid = _session_id(p.pid)
    if sid == 0:
        return True
    return name is None and sid is None


def frontend_listening_port() -> int | None:
    """Life_app の Vite が実際に待ち受けている番号（無ければ None）"""
    pids = {p.pid for p in find("frontend")}
    if not pids:
        return None
    try:
        ports = {c.laddr.port for c in psutil.net_connections(kind="tcp")
                 if c.status == psutil.CONN_LISTEN and c.laddr and c.pid in pids}
    except (psutil.Error, OSError) as e:
        log("launcher.log", f"画面の待ち受け番号を読めません: {type(e).__name__}: {e}")
        return None
    return min(ports) if ports else None


# ======================= 停止 =======================
def terminate(procs: list, logname: str = "launcher.log", label: str = "") -> int:
    """子プロセスごと止め、消えるまで待つ（最大5秒。残れば強制終了）。止めた数を返す。
    管理者で起動されたものなど、止められないものはログに残す"""
    victims = {}
    for p in procs:
        try:
            for ch in p.children(recursive=True):
                victims[ch.pid] = ch
            victims[p.pid] = p
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            victims.setdefault(p.pid, p)
    victims.pop(os.getpid(), None)
    alive = []
    for p in victims.values():
        try:
            p.terminate()
            alive.append(p)
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            log(logname, f"止められません（権限不足）: pid={p.pid} {label}")
    try:
        _gone, still = psutil.wait_procs(alive, timeout=5)
    except (psutil.Error, OSError) as e:
        log(logname, f"停止を待てませんでした（{label}）: {type(e).__name__}: {e}")
        still = []
    for p in still:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
            log(logname, f"止められません: pid={p.pid} {type(e).__name__} {label}")
    if alive:
        log(logname, f"停止 {label}: {len(alive)} プロセス")
    return len(alive)


def stop_scripts(scripts, logname: str = "launcher.log") -> None:
    procs = []
    for s in scripts:
        procs.extend(find("script", s))
    terminate(procs, logname, ",".join(scripts))


def stop_backend(logname: str = "launcher.log") -> None:
    terminate(find("backend"), logname, "本体")


def stop_frontend(logname: str = "launcher.log") -> None:
    terminate(find("frontend"), logname, "画面")


def dedupe(script: str, logname: str = "guard.log") -> None:
    """同じワーカーが2つ以上動いていたら、いちばん古いものだけ残す"""
    extra = roots(find("script", script))[1:]
    if extra:
        terminate(extra, logname, f"重複 {script}")


def ensure_running(script: str, logname: str, *, user_session_only: bool = False, start=None) -> bool:
    """重複を片づけ、止まっていたら起こす（launcher・ensure_workers 共通）。起こしたら True。
    start は起こし方（既定は venv の pythonw で start_script）"""
    dedupe(script, logname)
    if running(script, user_session_only=user_session_only):
        return False
    log(logname, f"{script} が止まっているので起動します")
    (start or (lambda: start_script(script)))()
    return True


# ======================= 起動 =======================
def spawn(args, cwd=None, logfile: str | None = None, env: dict | None = None) -> subprocess.Popen:
    """窓を出さずに起こす。logfile があれば出力をそこへ（logs/ の下）。
    CREATE_NO_WINDOW だけを使う（DETACHED_PROCESS を付けると出力が残らず、uvicorn・Vite の
    Ctrl+C による停止も届かなくなる。2026-11-06 に確認）。起こした側が終わっても子は動き続ける"""
    out = None
    if logfile:
        LOGS.mkdir(parents=True, exist_ok=True)
        out = open(LOGS / logfile, "a", encoding="utf-8", errors="replace")
    e = dict(os.environ)
    e.setdefault("PYTHONUTF8", "1")         # 子の Python の出力を UTF-8 に（cp932 で絵文字が書けず落ちるのを防ぐ）
    e.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        e.update(env)
    try:
        return subprocess.Popen(args, cwd=str(cwd or ROOT), creationflags=NO_WINDOW, close_fds=True, env=e,
                                stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT if out else None)
    finally:
        if out is not None:
            out.close()   # 子が自分の複製を持っているので、こちらの分は閉じてよい


def start_script(script: str, logfile: str = "workers.log") -> None:
    """desktop/ の .py を venv の pythonw で起こす（落ちたときの traceback は logfile に残る）"""
    spawn([str(VENV_PYW), str(DESKTOP_DIR / script)], logfile=logfile)


def start_notice(logname: str = "launcher.log") -> None:
    """お知らせ（lock_notice.py）を小窓と同じ pythonw で起こす。起こせなくてもほかの起動を止めない"""
    try:
        spawn([widget_python(), str(DESKTOP_DIR / NOTICE)], logfile="workers.log")
    except OSError as e:
        log(logname, f"{NOTICE} を起動できません: {type(e).__name__}: {e}")


def widget_python() -> str:
    """小窓を動かす pythonw。venv に PySide6 があれば venv、無ければ PATH の pythonw"""
    if (BACKEND_DIR / "venv" / "Lib" / "site-packages" / "PySide6").is_dir():
        return str(VENV_PYW)
    return "pythonw"


# ======================= 二重起動の防止 =======================
def acquire_lock(name: str, wait_sec: float = 120):
    """logs/<name>.lock を OS のロック（msvcrt.locking）で押さえる。押さえられたらファイルを返す
    （プロセスが終われば OS が自動で外す）。wait_sec 待っても取れなければ None"""
    import msvcrt
    LOGS.mkdir(parents=True, exist_ok=True)
    f = open(LOGS / f"{name}.lock", "a+")
    deadline = time.time() + wait_sec
    while True:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f
        except OSError:
            if time.time() >= deadline:
                f.close()
                return None
            time.sleep(1)


def release_lock(f) -> None:
    """acquire_lock で押さえたロックを外してファイルを閉じる（プロセスの途中で外したいとき。外せなくても止まらない）"""
    import msvcrt
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except (AttributeError, OSError, ValueError):
        pass
    try:
        f.close()
    except (AttributeError, OSError):
        pass


# ======================= スマホから使う（Tailscale Serve。docs/PHONE.md） =======================
# 画面（Vite・127.0.0.1 だけで待ち受け）を、本人の端末だけの私的なネットワーク（tailnet）に https で出す。
# インターネットに公開する Funnel は使わない（本体の remote_access も Funnel の要求を断る）。
# Tailscale のインストールはしない（依頼者が winget install --id Tailscale.Tailscale -e で入れる）
TAILSCALE_DEFAULT_EXE = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
TAILSCALE_HTTPS_PORT = 443


def tailscale_exe() -> str | None:
    """tailscale.exe の場所（PATH か既定のインストール先）。無ければ None"""
    import shutil
    found = shutil.which("tailscale")
    if found:
        return found
    return str(TAILSCALE_DEFAULT_EXE) if TAILSCALE_DEFAULT_EXE.exists() else None


def tailscale_run(args: list[str], timeout: float = 20) -> subprocess.CompletedProcess | None:
    """tailscale のコマンドを窓を出さずに実行する。tailscale が無い・実行できないときは None"""
    exe = tailscale_exe()
    if not exe:
        return None
    try:
        return subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None


def tailscale_self() -> dict:
    """この PC の Tailscale の名前とログインしているアカウント {"host": "…ts.net", "login": "…"}（分からなければ空）"""
    r = tailscale_run(["status", "--json"], timeout=10)
    if r is None or r.returncode != 0:
        return {"host": "", "login": ""}
    try:
        st = json.loads(r.stdout or "{}")
    except ValueError:
        return {"host": "", "login": ""}
    me = st.get("Self") or {}
    host = str(me.get("DNSName") or "").rstrip(".").lower()
    user = (st.get("User") or {}).get(str(me.get("UserID"))) or {}
    return {"host": host, "login": str(user.get("LoginName") or "")}


def serve_args(port: int) -> list[str]:
    """画面（127.0.0.1:<port>）を tailnet に https（443）で出す tailscale のコマンドの引数（--bg：PC を再起動しても残る）"""
    return ["serve", "--bg", f"--https={TAILSCALE_HTTPS_PORT}", f"http://127.0.0.1:{int(port)}"]


def serve_off_args() -> list[str]:
    return ["serve", f"--https={TAILSCALE_HTTPS_PORT}", "off"]


def serve_frontend(port: int | None = None) -> tuple[bool, str]:
    """画面を tailnet に出す（今の画面の番号）。(できたか, tailscale の出力)"""
    r = tailscale_run(serve_args(port or frontend_port()))
    if r is None:
        return False, "tailscale が見つかりません"
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def serve_off() -> tuple[bool, str]:
    r = tailscale_run(serve_off_args())
    if r is None:
        return False, "tailscale が見つかりません"
    return r.returncode == 0, (r.stdout + r.stderr).strip()


# ======================= ワーカー用：DB の読み取り =======================
def read_settings(keys, timeout: float = 5) -> dict | None:
    """settings テーブルから keys の値を読む（読み取り専用）。読めなければ None。
    ワーカーは None のとき「前回読めた値」を使い、一度も読めていなければ制限する（安全側）"""
    try:
        con = sqlite3.connect(f"file:{DB_FILE.as_posix()}?mode=ro", uri=True, timeout=timeout)
        try:
            marks = ",".join("?" for _ in keys)
            rows = con.execute(f"SELECT key, value FROM settings WHERE key IN ({marks})", list(keys)).fetchall()
        finally:
            con.close()
        out = {}
        for k, v in rows:
            try:
                out[k] = json.loads(v)
            except (TypeError, ValueError):
                out[k] = None
        return out
    except (sqlite3.Error, OSError):
        return None   # 読めない（ロック中・ファイルが無い）＝呼び出し側が「前回の値か、制限」を選ぶ（安全側）
    except Exception as e:   # 想定外でもワーカーを落とさない（落ちると見守りが起こすまで制限が外れる）
        log("workers.log", f"設定を読めません（想定外）: {type(e).__name__}: {e}")
        return None


# ======================= 本体の API・ログ（小窓・記録のワーカーが使う。2026-11-08） =======================
# 小窓（widget/）・pc_tracker・webcam_worker が別々に urllib の書き方を持っていたのをまとめた。
# 制限のワーカー（blocker / site_blocker / stop_guard）は API を叩かず DB を読むだけなので使わない。
# 本体の生存確認は上の backend_alive() を使う。


class ApiError(Exception):
    """本体が返事をしたが、成功ではなかった（status は HTTP の番号）。
    つながらない・時間切れは OSError（urllib.error.URLError を含む）のまま呼ぶ側へ"""

    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"HTTP {status} {detail}".strip())
        self.status = status
        self.detail = detail


def _api_request(req, timeout: float):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except OSError:
            detail = ""
        raise ApiError(e.code, detail) from None
    return json.loads(raw.decode("utf-8")) if raw.strip() else None


def api_get(path: str, timeout: float = 3.0, headers: dict | None = None):
    """本体へ GET して JSON を返す（失敗は ApiError / OSError。返事が JSON でなければ ValueError）"""
    if headers:
        return _api_request(urllib.request.Request(backend_url() + path, headers=dict(headers)), timeout)
    return _api_request(backend_url() + path, timeout)


def api_post(path: str, body, timeout: float = 3.0, method: str = "POST", headers: dict | None = None):
    """本体へ JSON を送って、返事の JSON（空なら None）を返す（失敗は ApiError / OSError / ValueError）"""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(backend_url() + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    return _api_request(req, timeout)


def read_worker_secret() -> str:
    """本体が書いたワーカーの合言葉（無い・読めなければ空）"""
    try:
        return WORKER_SECRET_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def get_logger(name: str, filename: str) -> logging.Logger:
    """logs/<filename> に書く標準の logging（大きくなったら .1 .2 … に回す）。何度呼んでも書き先は1つだけ。
    print の出力（launcher が logs/widget.log・workers.log に向けている）とは別のファイルにする
    （同じファイルをほかのプロセスが開いていると、Windows では回せないため）"""
    logger = logging.getLogger(name)
    if not any(getattr(h, "fc_file", None) == filename for h in logger.handlers):
        try:
            LOGS.mkdir(parents=True, exist_ok=True)
            h = logging.handlers.RotatingFileHandler(LOGS / filename, maxBytes=LOG_MAX_BYTES,
                                                     backupCount=LOG_BACKUPS, encoding="utf-8", delay=True)
            h.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
            h.fc_file = filename
            logger.addHandler(h)
        except OSError:
            pass   # ログが書けなくても本来の仕事は止めない
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger
