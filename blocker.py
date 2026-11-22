"""ゲームブロッカー（React + FastAPI 版に接続した独立ワーカー）。

「ゲーム解放条件」を満たしていない間、設定に登録されたプロセス
（ゲームの .exe）を検知して終了させ続ける。条件を満たすと自動で解除。

SQLite（backend/data/focus_cafe.db）を読み取り専用で2秒ごとに読み直すので、
設定変更はワーカー再起動なしで反映される。解放の判定は backend/app/policy.py（本体と共通）。
DB が読めないときは前回読めた内容で続け、一度も読めていなければ止める側（安全側）に倒す。

- 起動: start_all.bat・見守りタスクが自動で起こす（手で動かすなら python blocker.py）
- 停止: stop_all.bat（制限中は AI 審査つきの申請が必要）。窓は無い（pythonw で動く）
"""
import time
from pathlib import Path

import psutil

import appctl

policy = appctl.import_policy()   # 本体と同じ解放判定と自動検知の一覧（backend/app/policy.py。標準ライブラリだけ）

DB_FILE = appctl.DB_FILE
SETTING_KEYS = ("block_enabled", "block_off_date", "block_process_list", "emergency_unlock_day", "gate_today")
CHECK_INTERVAL_SEC = 2  # 監視間隔
LOG_NAME = "blocked.log"   # 止めた記録（制限タブで見られる：gate_api.blocked_log）

# ---- 自動検知（設定に書かなくても止める。一覧は policy.py に1つだけ） ----
BUILTIN_BLOCK = policy.GAME_LAUNCHERS
GAME_PATH_PARTS = policy.GAME_PATH_PARTS
GAME_SIBLING_FILES = policy.GAME_SIBLING_FILES
GAME_SUFFIX_HINTS = policy.GAME_SUFFIX_HINTS
NEVER_BLOCK = policy.NEVER_BLOCK


def looks_like_game(name_lower: str, exe_path: str) -> bool:
    """設定に無くてもゲームと判定する（ランチャー名／インストール場所／同じフォルダの部品）"""
    if name_lower in BUILTIN_BLOCK:
        return True
    if name_lower.endswith(GAME_SUFFIX_HINTS):
        return True
    return game_by_location(exe_path)


def game_by_location(exe_path: str) -> bool:
    """実行ファイルの場所・同じフォルダの部品だけでゲームと判定する（名前は見ない）。
    名前を変えても場所は変わらないので、NEVER_BLOCK より優先する"""
    p = (exe_path or "").lower()
    if not p:
        return False
    if any(part in p for part in GAME_PATH_PARTS):
        return True
    try:
        folder = Path(exe_path).parent
        for f in GAME_SIBLING_FILES:
            if (folder / f).exists():
                return True
    except (OSError, ValueError):
        return False   # 場所を調べられない＝場所では判定しない（名前による判定は別に行う）
    return False


_logged_pids: dict[int, float] = {}   # 止めたことを記録したプロセス（同じプロセスを何度も記録しない）
LOGGED_KEEP_SEC = 3600


def log_kill(pid: int, name: str, path: str, now: float | None = None) -> bool:
    """止めた記録を1回だけ書く（制限タブで見られる）。書いたら True。
    止めるのに失敗して次の見回りでまた止めたときも、同じプロセスなら記録は増やさない"""
    now = time.time() if now is None else now
    for p, t in list(_logged_pids.items()):
        if now - t > LOGGED_KEEP_SEC:
            del _logged_pids[p]   # 番号は使い回されるので、古いものは忘れる
    if pid in _logged_pids:
        return False
    _logged_pids[pid] = now
    appctl.log(LOG_NAME, f"game {name} {path}")
    return True


def is_target(name: str, exe: str, blocked_names_lower) -> bool:
    """止める対象のプロセスか（設定の一覧＋自動検知）。お知らせ（lock_notice.py）も同じ判定を使う"""
    nl = name.lower()
    # NEVER_BLOCK は名前だけの判定なので、ゲームの場所にある exe には効かせない
    # （ゲームの exe を code.exe などに改名して検知を逃れる抜け道を防ぐ。2026-11-06）
    if nl in NEVER_BLOCK and not game_by_location(exe):
        return False
    return nl in blocked_names_lower or looks_like_game(nl, exe)


def block_names(settings: dict) -> set:
    """設定 block_process_list を小文字の集合に（壊れていれば空＝自動検知分だけ）"""
    names = settings.get("block_process_list") or []
    if not isinstance(names, list):
        names = []
    return {str(n).strip().lower() for n in names if str(n).strip()}


def stop_process(proc, wait_sec: float = 3) -> bool:
    """止める（wait_sec 秒待って残れば強制終了）。終わったのを確かめられたら True、強制終了のあとも残っていれば False。
    権限が無いときなどは psutil の例外のまま呼び出し側へ"""
    proc.terminate()
    try:
        proc.wait(timeout=wait_sec)
        return True
    except psutil.TimeoutExpired:
        pass
    proc.kill()
    try:
        proc.wait(timeout=wait_sec)
        return True
    except psutil.TimeoutExpired:
        return False


def kill_blocked(blocked_names_lower):
    """ブロック対象プロセスを終了させる。設定の一覧＋自動検知。名前は大文字小文字を無視。
    記録は止められたあとに、同じプロセスにつき1回だけ書く"""
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            name = proc.info.get("name")
            if not name:
                continue
            exe = proc.info.get("exe") or ""
            if not is_target(name, exe, blocked_names_lower):
                continue
            if stop_process(proc):
                log_kill(proc.pid, name, exe)
            elif proc.pid not in _logged_pids:   # 強制終了しても残っている（次の確認でまた止める）。記録は1回だけ
                appctl.log("workers.log", f"止められません（強制終了のあとも動いています）: {name} pid={proc.pid}")
                _logged_pids[proc.pid] = time.time()
        except psutil.NoSuchProcess:
            continue   # 調べている間に終わった
        except (psutil.AccessDenied, psutil.TimeoutExpired) as e:
            # 管理者で起動されたゲームなどは止められない（見守りが SYSTEM なら止められる）。記録は1回だけ
            if proc.pid not in _logged_pids:
                appctl.log("workers.log", f"止められません: {proc.info.get('name')} pid={proc.pid} {type(e).__name__}")
                _logged_pids[proc.pid] = time.time()
        except Exception as e:
            # 想定外でもループは絶対に落とさない（落ちると見守りが起こすまで制限が外れる）
            appctl.log("workers.log", f"ゲームの確認で想定外のエラー: {type(e).__name__}: {e}")
            continue


def main():
    print("ゲームブロッカーを起動しました（止めるのは stop_all.bat。制限中は AI 審査つきの申請が必要）。")
    print(f"監視対象DB: {DB_FILE}")
    settings = {}   # 前回読めた設定（DB が一時的に読めないときに使う。最初は空＝制限する）
    while True:
        fresh = appctl.read_settings(SETTING_KEYS)
        if fresh is not None:
            settings = fresh
        try:
            if policy.block_active(settings, "game") and not policy.worker_unlocked(settings, "game"):
                # 設定が壊れていても自動検知分は止め続ける（一覧が空でも自動検知分は止める）
                kill_blocked(block_names(settings))
        except Exception as e:
            # 想定外の設定値などでワーカーごと落ちると、見守りタスクが起こすまで制限が外れるため、
            # ループは止めず、判定できないときは制限する（自動検知分を止める）
            appctl.log("workers.log", f"ゲーム制限の判定で想定外のエラー（制限を続けます）: {type(e).__name__}: {e}")
            kill_blocked(set())
        time.sleep(CHECK_INTERVAL_SEC)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nゲームブロッカーを停止しました。")
