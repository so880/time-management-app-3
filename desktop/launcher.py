"""窓を出さない起動役（start_all.bat / restart_all.bat / 見守りタスクから呼ばれる）。

使い方:
  pythonw launcher.py          … 全部起動し、準備ができたらブラウザを開く（start_all.bat）
  pythonw launcher.py auto     … 全部起動する（見守りタスク・ログオン時用）。ブラウザは PC の起動ごとに1回だけ開く
  （どちらも、アプリのタブがもう開いていれば新しく開かず、そのタブに最新にするよう頼む：open_or_refresh_tab）
  pythonw launcher.py widget   … 小窓だけ起こす
  pythonw launcher.py backend  … 本体だけ起動し直す（本体の .py を変えたあと。画面・小窓・ワーカーはそのまま）
  pythonw launcher.py restart  … 全部止めて最新のコードで起動し直す（restart_all.bat。ブラウザは開かない）

起動するもの（すべてウィンドウなし。出力は logs/ に書く）:
  - 制限・記録ワーカー blocker.py / site_blocker.py / pc_tracker.py / webcam_worker.py（venv の pythonw）
  - 小窓 quick_widget.py（計測中の状態はファイルに残るので、restart で止めても続きから再開する）
  - 制限が始まる前のお知らせ lock_notice.py（表示だけ。小窓と同じ pythonw）
  - 本体   python -m fastapi run（自動再読み込みなし・127.0.0.1 のみ） → logs/backend.log
  - 画面   npm run dev（Vite。本体へは Vite の proxy で中継）            → logs/frontend.log
  - 見守りタスク「FocusCafe Guard」（appctl.GUARD_TASK）が無い・登録されたコマンドが今の場所（desktop/ensure_workers.py）と違えば登録
知らない引数で呼ばれたら、何もせずにログに残して終わる。

ポート：本体は 8000、画面は 5173 を使う。他のアプリが使っていれば空いている番号を自分で選び、
backend/data/runtime.json に書く（小窓・ワーカー・ブラウザはそこから接続先を知る。appctl.py）。

本体を `fastapi dev`（自動再読み込み）で動かさない理由（2026-11-06）：Windows では再読み込みのとき
古いプロセスに Ctrl+C を送って止めるが、窓のない起動では届かず、古いコードのまま居座っていた。
本体のコードを変えたら `launcher.py backend`（または restart_all.bat）で起動し直す。
"""
import subprocess
import sys
import time
import traceback

import appctl

LOGNAME = "launcher.log"
MODES = ("", "auto", "widget", "backend", "restart")


def log(msg: str) -> None:
    appctl.log(LOGNAME, msg)


# ======================= 各部品 =======================
def ensure_workers(restart: bool = False) -> None:
    """ワーカーを起こす。restart=True なら止めてから最新のコードで起こし直す"""
    if restart:
        appctl.stop_scripts(appctl.WORKERS, LOGNAME)
    for s in appctl.WORKERS:
        appctl.ensure_running(s, LOGNAME)


def ensure_widget(restart: bool = False) -> None:
    if restart:
        appctl.stop_scripts((appctl.WIDGET,), LOGNAME)   # 計測中でも状態ファイルから続きを再開する
    if not appctl.running(appctl.WIDGET):
        appctl.spawn([appctl.widget_python(), str(appctl.DESKTOP_DIR / appctl.WIDGET)], logfile="widget.log")
        log("小窓を起動しました")


def ensure_notice(restart: bool = False) -> None:
    """制限が始まる前のお知らせ（lock_notice.py。小窓と同じ PySide6 の pythonw で動かす）"""
    if restart:
        appctl.stop_scripts((appctl.NOTICE,), LOGNAME)
    appctl.ensure_running(appctl.NOTICE, LOGNAME, start=lambda: appctl.start_notice(LOGNAME))


def wait_until(check, seconds: int) -> bool:
    for _ in range(seconds):
        if check():
            return True
        time.sleep(1)
    return check()


def ensure_backend(force_restart: bool = False) -> int:
    """本体が動いていなければ起動する。使っている番号を返す"""
    port = appctl.backend_port()
    if not force_restart and appctl.backend_alive(port):
        return port
    appctl.stop_backend(LOGNAME)   # 応答しない古い本体（固まった・古いコードのまま）を片づける
    port = appctl.choose_port(appctl.BACKEND_PORTS, preferred=appctl.BACKEND_PORTS[0])
    if port != appctl.BACKEND_PORTS[0]:
        log(f"本体：{appctl.BACKEND_PORTS[0]} 番は他のアプリが使用中なので {port} 番を使います")
    appctl.write_runtime(backend_port=port)
    appctl.spawn([str(appctl.VENV_PY), "-m", "fastapi", "run", "app/main.py",
                  "--host", "127.0.0.1", "--port", str(port)],
                 cwd=appctl.BACKEND_DIR, logfile="backend.log")
    if wait_until(lambda: appctl.backend_alive(port), 60):
        log(f"本体を起動しました（{port} 番）")
    else:
        log(f"⚠ 本体が60秒以内に応答しません（{port} 番）。logs/backend.log を確認してください")
    return port


def ensure_frontend(api_port: int, force_restart: bool = False) -> int:
    """画面（Vite）が動いていて、今の本体へ中継していればそのまま。違えば起動し直す。使っている番号を返す"""
    rt = appctl.read_runtime()
    cur = appctl.frontend_listening_port()
    if (not force_restart and cur is not None and cur == rt.get("frontend_port")
            and rt.get("frontend_api_port") == api_port):
        return cur
    appctl.stop_frontend(LOGNAME)
    port = appctl.choose_port(appctl.FRONTEND_PORTS, preferred=appctl.FRONTEND_PORTS[0])
    if port != appctl.FRONTEND_PORTS[0]:
        log(f"画面：{appctl.FRONTEND_PORTS[0]} 番は他のアプリが使用中なので {port} 番を使います")
    appctl.write_runtime(frontend_port=port, frontend_api_port=api_port)
    # --strictPort：指定した番号が使えなければ別の番号に逃げずに失敗する（番号がずれて接続先が分からなくなるのを防ぐ）
    appctl.spawn(["cmd", "/c", "npm", "run", "dev", "--", "--port", str(port), "--strictPort"],
                 cwd=appctl.FRONTEND_DIR, logfile="frontend.log",
                 env={"LIFEAPP_API_PORT": str(api_port)})
    if wait_until(lambda: appctl.frontend_listening_port() == port, 60):
        log(f"画面を起動しました（{port} 番 → 本体 {api_port} 番へ中継）")
    else:
        log(f"⚠ 画面が60秒以内に起動しません（{port} 番）。logs/frontend.log を確認してください")
    return port


def ensure_remote_serve() -> None:
    """設定「スマホから使う」（remote_enabled）がオンなら、今の画面の番号を Tailscale Serve で tailnet に出し直す
    （画面の番号が変わってもスマホの URL は同じまま）。オフ・tailscale が無いときは何もしない（docs/PHONE.md）"""
    s = appctl.read_settings(["remote_enabled"]) or {}
    if not s.get("remote_enabled"):
        return
    ok, out = appctl.serve_frontend(appctl.frontend_port())
    log(f"スマホから使う：Tailscale Serve を{'設定しました' if ok else '設定できません'}（画面 {appctl.frontend_port()} 番）"
        + ("" if ok else f"：{out[:200]}"))


def _schtasks(args: list[str]) -> tuple[int, str]:
    """schtasks を窓を出さずに実行して (終了コード, 出力)。窓のない起動では日本語の表示（cp932）になり、
    PYTHONUTF8 の有無で既定の読み方が変わるので、UTF-8 → cp932 の順に自分で読む（diag.run と同じ）"""
    r = subprocess.run(["schtasks", *args], capture_output=True, stdin=subprocess.DEVNULL,
                       creationflags=appctl.NO_WINDOW)
    raw = (r.stdout or b"") + (r.stderr or b"")
    for enc in ("utf-8", "cp932"):
        try:
            return r.returncode, raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return r.returncode, raw.decode("utf-8", "replace")


def _runs_as_system(query_out: str) -> bool:
    """schtasks /Query /V /FO LIST の出力で、タスクが SYSTEM として動くか（英語・日本語の表示のどちらでも）"""
    for line in query_out.splitlines():
        label, _, value = line.partition(":")
        if label.strip() in ("Run As User", "ユーザーとして実行") and "SYSTEM" in value.upper():
            return True
    return False


def guard_task_command() -> str:
    """見守りタスクに登録するコマンド（venv の pythonw で desktop\\ensure_workers.py）"""
    return f'"{appctl.VENV_PYW}" "{appctl.DESKTOP_DIR / "ensure_workers.py"}"'


def ensure_guard_task() -> None:
    """見守りタスク（1分ごとに ensure_workers.py）が無い、または登録されているコマンドが今の場所の
    ensure_workers.py でなければ（古い ensure_workers.bat・フォルダの整理の前の C:\\Life_app\\ensure_workers.py など）登録し直す。
    登録の内容（今のユーザー・1分ごと）は scripts\\install_guard_task.bat と同じ"""
    script = str(appctl.DESKTOP_DIR / "ensure_workers.py").lower()
    try:
        rc, out = _schtasks(["/Query", "/TN", appctl.GUARD_TASK, "/V", "/FO", "LIST"])
        if rc == 0 and script in out.lower():
            return
        if rc == 0 and _runs_as_system(out):
            # 強化設定（harden_install.bat）の SYSTEM のタスクを、通常の権限のタスクで置き換えない（制限を弱めない）
            log("⚠ 見守りタスク（SYSTEM）のコマンドが今の場所と違います。管理者で scripts\\harden_install.bat を"
                "実行し直してください（ここでは置き換えません）")
            return
        # /F：同じ名前のタスクがあれば置き換える（先に消さない：登録に失敗したときにタスクが無くならないように）
        # ONLOGON のタスクは管理者権限が要るので harden_install.bat に任せる（1分ごとのタスクで十分）
        rc, out = _schtasks(["/Create", "/TN", appctl.GUARD_TASK, "/SC", "MINUTE", "/MO", "1",
                             "/TR", guard_task_command(), "/F"])
        if rc == 0:
            log(f"見守りタスクを登録しました: {guard_task_command()}")
        else:
            log(f"⚠ 見守りタスクを登録できません（終了コード {rc}）: {out.strip()[:200]}")
    except (OSError, subprocess.SubprocessError) as e:
        log(f"見守りタスクの確認・登録に失敗: {type(e).__name__}: {e}")


def open_browser() -> None:
    """ブラウザでアプリを開き、launcher.log に1行残す（PC の起動後にタブが1枚だけ開くかを、あとから確かめるため）"""
    import webbrowser
    url = appctl.frontend_url()
    if webbrowser.open(url):
        log(f"ブラウザでアプリを開きました: {url}")
    else:
        log(f"⚠ ブラウザでアプリを開けませんでした: {url}")


RELOCK_WAIT_SEC = 60   # タブを待ったあと、開く前に起動役のロックを取り直すときに待つ上限


def open_or_refresh_tab(relock: bool = False) -> None:
    """アプリのタブがもう開いていれば新しく開かず、そのタブに「最新にして」と頼む。無ければブラウザで開く。
    本体を起動したばかりなら、ブラウザが前回のタブを復元して知らせてくるまで少し待ってから決める（appctl.app_tab_open）。
    relock：起動役のロックを外して待っていた（main）。開く前にロックを取り直し（RELOCK_WAIT_SEC まで）、その間に
    stop_all.bat all で止められていないか・restart_all などの間にタブが知らせてきていないかを確かめ直す。取れなければ開かない"""
    if appctl.app_tab_open():
        appctl.request_tab_refresh()
        log("アプリのタブが開いているので、新しいタブは開きません（そのタブに戻ると最新の状態に読み直します）")
        return
    if not relock:
        open_browser()
        return
    lock = appctl.acquire_lock("launcher", wait_sec=RELOCK_WAIT_SEC)
    if lock is None:
        log("別の起動役が動いているので、ブラウザは開きません")
        return
    try:
        if appctl.stopped_by_user():
            log("stop_all.bat all で止められたので、ブラウザは開きません")
            return
        if appctl.app_tab_open(wait_sec=0, restart_wait=False):
            appctl.request_tab_refresh()
            log("アプリのタブが開いているので、新しいタブは開きません（そのタブに戻ると最新の状態に読み直します）")
            return
        open_browser()
    finally:
        appctl.release_lock(lock)


# ======================= 入口 =======================
def main() -> None:
    mode = (sys.argv[1] if len(sys.argv) > 1 else "").lower()
    if mode not in MODES:
        log(f"知らない起動の仕方なので何もしません: {mode!r}（使えるもの: {', '.join(m or '（なし）' for m in MODES)}）")
        return
    if not appctl.VENV_PY.exists():
        log("venv が見つかりません（scripts\\setup_env.bat を先に実行）")
        return
    # 二重起動の防止（見守りタスクの auto と start_all が重なった等）：先に動いている方が終わるまで待つ
    lock = appctl.acquire_lock("launcher", wait_sec=150)
    if lock is None:
        log("別の launcher が終わらないので中止します")
        return
    if mode == "widget":
        ensure_widget()
        return
    if mode == "backend":
        api = ensure_backend(force_restart=True)
        ensure_frontend(api)   # 本体の番号が変わったときだけ画面も起動し直す
        ensure_remote_serve()
        return

    restart = mode == "restart"
    appctl.write_runtime(stopped_by_user=False)   # stop_all.bat all の「本人が止めた」を解除
    ensure_guard_task()
    ensure_workers(restart=restart)
    api = ensure_backend(force_restart=restart)
    ensure_frontend(api, force_restart=restart)
    ensure_remote_serve()   # スマホから使う（オンのときだけ）
    ensure_widget(restart=restart)
    ensure_notice(restart=restart)
    log(f"起動完了：本体 {api} 番・画面 {appctl.frontend_port()} 番")
    # ブラウザを開くのは start_all.bat（引数なし）と、PC の起動のあと最初の auto（見守りタスク）。restart はすでに開いているタブが
    # 画面の再起動後に自動で再接続するので新しいタブを開かない
    # 見守りタスクの auto は、PC を起動してから1回目だけ開く（runtime.json の browser_boot。毎分開かない）
    # どちらも、アプリのタブがもう開いていれば新しく開かない（open_or_refresh_tab。2026-11-19）
    # タブを待つ間（本体の再起動の直後は最大 appctl.TAB_RESTART_WAIT_SEC）は起動役のロックを外す：見守り（ensure_workers）は
    # 起動役のロックがあると何もしないので、持ったままだと制限のワーカーを起こすのが遅れる（2026-12-04）。
    # ワーカー・本体・画面はここまでで起こし終えている。ブラウザを開くかの判断は別のロック（browser）で1本だけにする
    if mode == "" or (mode == "auto" and not appctl.same_boot(appctl.read_runtime().get("browser_boot"))):
        appctl.write_runtime(browser_boot=appctl.boot_time())
        appctl.release_lock(lock)
        browser = appctl.acquire_lock("browser", wait_sec=0)
        if browser is None:
            log("別の起動役がブラウザを開くか確かめているので、ここでは開きません")
            return
        open_or_refresh_tab(relock=True)


if __name__ == "__main__":
    log(f"起動役を開始: {sys.executable} {sys.argv[1:]}")
    try:
        main()
    except Exception:
        log("起動役のエラー:\n" + traceback.format_exc())
