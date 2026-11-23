"""見守り：制限・記録のワーカーと、本体（アプリ）が止まっていたら起こす。

タスクスケジューラ「FocusCafe Guard」（appctl.GUARD_TASK）から1分ごとに pythonw.exe で実行される（窓を一切出さない）。
手で実行しても害はない。

- ワーカー（blocker / site_blocker / pc_tracker / webcam_worker）：止まっていれば起こす。重複は古い方を残す
- 本体・画面：本体が応答しない、または画面（Vite）が動いていなければ launcher.py auto で起こす（制限の判定は本体が
  60秒ごとに更新するため。本体が止まったままだとワーカーは安全側＝制限に倒れる）。PC の起動のあと最初の launcher auto は
  ブラウザでアプリを1回開く。ただし stop_all.bat all で本人が止めたときは起こさない（次に PC を起動するまで。appctl.stopped_by_user）
- 制限が始まる前のお知らせ（lock_notice.py）：止まっていれば起こす（stop_all.bat all で止めたときは起こさない）
- logs/_request.txt に "restart" か "diag" とあれば実行して消す（AI が遠隔で再起動・診断するため）

SYSTEM として動いているとき（harden_install.bat が SYSTEM のタスクにする）の決まり（appctl.is_system で判定）:
- 起こすのは制限のワーカー（blocker。site_blocker はユーザーのセッションのタスクに頼む）だけ
- logs/_request.txt は読まない・消さない：だれでも書けるファイルで SYSTEM に launcher（画面の npm など
  ユーザーが書き換えられるもの）を動かさせないため。本体・画面・小窓・お知らせ・記録のワーカーも SYSTEM では起こさない
  （ユーザーの画面が要る・ユーザーの権限で動かすもの。通常の権限の見守り・launcher が起こす）
- SYSTEM かどうか確かめられないときは SYSTEM とみなす（上の処理をしない側）
"""
import subprocess

import appctl

REQUEST_FILE = appctl.LOGS / "_request.txt"
LOGNAME = "guard.log"
REQUESTS = ("restart", "diag")
REQUEST_MAX_BYTES = 64


def glog(msg: str) -> None:
    appctl.log(LOGNAME, msg)


def run_launcher(mode: str) -> None:
    appctl.spawn([str(appctl.VENV_PYW), str(appctl.DESKTOP_DIR / "launcher.py"), mode])


def handle_request(is_system: bool) -> None:
    """許可するのは "restart" と "diag" だけ。SYSTEM として動いているときは何もしない（権限の抜け道にしないため）"""
    if is_system or not REQUEST_FILE.exists():
        return
    try:
        if REQUEST_FILE.stat().st_size > REQUEST_MAX_BYTES:
            raise ValueError("大きすぎます")
        req = REQUEST_FILE.read_text(encoding="utf-8").strip().lower()
        REQUEST_FILE.unlink()
    except (OSError, ValueError, UnicodeDecodeError) as e:
        glog(f"依頼ファイルを読めません: {type(e).__name__}: {e}")
        return
    if req not in REQUESTS:
        glog(f"知らない依頼なので無視します: {req[:20]!r}")
        return
    glog(f"依頼を受けました: {req}")
    try:
        if req == "restart":
            run_launcher("restart")
        else:
            appctl.spawn([str(appctl.VENV_PYW), str(appctl.ROOT / "scripts" / "diag.py")])
        glog(f"依頼を実行しました: {req}")
    except OSError as e:
        glog(f"依頼を実行できません: {req}: {type(e).__name__}: {e}")


def start_site_blocker(is_system: bool) -> None:
    """site_blocker は最前面ウィンドウを見るので、ログオン中のユーザーの画面で動く必要がある"""
    if is_system:
        subprocess.run(["schtasks", "/Run", "/TN", appctl.SITE_BLOCKER_TASK], check=False,
                       creationflags=appctl.NO_WINDOW)
    else:
        appctl.start_script("site_blocker.py")


def main() -> None:
    if not appctl.VENV_PYW.exists():
        return
    # 二重実行の防止（前回の見守りが固まっていても、OS のロックはプロセスが終われば外れる）
    lock = appctl.acquire_lock("guard", wait_sec=0)
    if lock is None:
        glog("前回の見守りがまだ動いているので今回は何もしません")
        return
    # launcher.py が起動・再起動の途中なら今回は何もしない（同じワーカーを両方が起こして二重になるのを防ぐ）
    launcher_lock = appctl.acquire_lock("launcher", wait_sec=0)
    if launcher_lock is None:
        glog("起動役（launcher）が動いているので今回は何もしません")
        return
    is_system = appctl.is_system()
    handle_request(is_system)
    for s in appctl.WORKERS:
        appctl.dedupe(s, LOGNAME)
    # 制限のワーカー（SYSTEM でも起こす）
    appctl.ensure_running("blocker.py", LOGNAME)
    appctl.ensure_running("site_blocker.py", LOGNAME, user_session_only=True,
                          start=lambda: start_site_blocker(is_system))
    if is_system:
        return   # ここから先はユーザーの権限・画面で動かすもの（SYSTEM では起こさない）
    appctl.ensure_running("pc_tracker.py", LOGNAME)
    # カメラはログオン中のユーザーのセッションでしか見えない
    appctl.ensure_running("webcam_worker.py", LOGNAME, user_session_only=True)
    if appctl.stopped_by_user():
        return   # stop_all.bat all で本人が止めた：お知らせ・本体・画面は起こさない（start_all か PC の再起動で解除）
    # 制限が始まる前のお知らせ（画面に出すのでユーザーのセッションだけ）
    appctl.ensure_running(appctl.NOTICE, LOGNAME, user_session_only=True,
                          start=lambda: appctl.start_notice(LOGNAME))
    # 本体・画面：止まっていたら起こす（launcher auto が全部をそろえ、PC の起動ごとに1回だけブラウザを開く）
    if not appctl.backend_alive():
        glog("本体が応答しないので launcher auto を起動します")
        run_launcher("auto")
    elif appctl.frontend_listening_port() is None:
        glog("画面（Vite）が動いていないので launcher auto を起動します")
        run_launcher("auto")


if __name__ == "__main__":
    # 固まったときに「どこで止まっているか」を logs/guard_hang.txt に残して終了する（50秒で打ち切り）
    try:
        import faulthandler
        appctl.LOGS.mkdir(parents=True, exist_ok=True)
        _hf = open(appctl.LOGS / "guard_hang.txt", "a", encoding="utf-8")
        faulthandler.dump_traceback_later(50, exit=True, file=_hf)
    except (OSError, RuntimeError) as e:
        appctl.log(LOGNAME, f"固まったときの記録を準備できません: {type(e).__name__}: {e}")
    try:
        main()
    except Exception as e:
        glog(f"見守りのエラー: {type(e).__name__}: {e}")
