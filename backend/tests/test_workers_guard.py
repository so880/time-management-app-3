"""ワーカー・見守り・起動役のテスト：SYSTEM の判定・遠隔の依頼の扱い・止めた記録は1回・知らない起動の仕方・
ワーカーが読む制限の一覧が policy の1か所にあること。実際のプロセスは止めない・起こさない（差し替える）"""
import types

import pytest

import appctl
import blocker
import ensure_workers
import launcher
import site_blocker
import stop_guard
from app import gate_api, policy


class _Proc:
    """psutil.Process の代わり（username とセッション番号だけ）"""

    def __init__(self, name=None, error=False, pid=1234):
        self._name, self._error, self.pid = name, error, pid

    def username(self):
        if self._error:
            raise appctl.psutil.AccessDenied(self.pid)
        return self._name


# ---------- SYSTEM の判定（R-H2） ----------
@pytest.mark.parametrize("name, sid, expected", [
    ("NT AUTHORITY\\SYSTEM", 0, True),
    ("NT AUTHORITY\\SYSTEM", None, True),
    ("DESKTOP-ABC\\so880", 1, False),
    ("DESKTOP-ABC\\so880", 0, True),       # セッション 0（サービスの場所）は SYSTEM 扱い
    (None, 1, False),                      # 名前が読めなくても、ユーザーのセッションなら違う
    (None, None, True),                    # どちらも分からない → SYSTEM とみなす（危ない処理をしない側）
])
def test_is_system(monkeypatch, name, sid, expected):
    monkeypatch.setattr(appctl, "_session_id", lambda pid: sid)
    assert appctl.is_system(_Proc(name, error=name is None)) is expected


def test_is_system_ignores_username_env(monkeypatch):
    """環境変数 USERNAME は見ない（SYSTEM では "PC名$" になる・だれでも変えられる）"""
    monkeypatch.setenv("USERNAME", "SYSTEM")
    monkeypatch.setattr(appctl, "_session_id", lambda pid: 1)
    assert appctl.is_system(_Proc("DESKTOP-ABC\\so880")) is False


# ---------- 遠隔の依頼（_request.txt）は SYSTEM では読まない（R-H3） ----------
@pytest.fixture()
def request_file(tmp_path, monkeypatch):
    f = tmp_path / "_request.txt"
    monkeypatch.setattr(ensure_workers, "REQUEST_FILE", f)
    started = []
    monkeypatch.setattr(ensure_workers, "run_launcher", lambda mode: started.append(("launcher", mode)))
    monkeypatch.setattr(appctl, "spawn", lambda args, **k: started.append(("spawn", args)))
    return f, started


def test_request_ignored_as_system(request_file):
    f, started = request_file
    f.write_text("restart", encoding="utf-8")
    ensure_workers.handle_request(is_system=True)
    assert started == [] and f.exists()        # 読まない・消さない・何も起こさない


def test_request_restart_as_user(request_file):
    f, started = request_file
    f.write_text("restart\n", encoding="utf-8")
    ensure_workers.handle_request(is_system=False)
    assert started == [("launcher", "restart")] and not f.exists()


def test_unknown_or_large_request_is_ignored(request_file):
    f, started = request_file
    f.write_text("powershell -c evil", encoding="utf-8")
    ensure_workers.handle_request(is_system=False)
    f.write_text("restart" + " " * 100, encoding="utf-8")
    ensure_workers.handle_request(is_system=False)
    assert started == []


def test_guard_as_system_starts_only_lock_workers(monkeypatch):
    """SYSTEM の見守りは制限のワーカーだけを起こす（記録のワーカー・お知らせ・本体は起こさない）"""
    calls = []
    monkeypatch.setattr(appctl.VENV_PYW.__class__, "exists", lambda self: True)
    monkeypatch.setattr(appctl, "acquire_lock", lambda name, wait_sec=0: object())
    monkeypatch.setattr(appctl, "is_system", lambda proc=None: True)
    monkeypatch.setattr(appctl, "dedupe", lambda s, logname="": None)
    monkeypatch.setattr(appctl, "ensure_running", lambda s, logname, **k: calls.append(s) or True)
    monkeypatch.setattr(appctl, "backend_alive", lambda: False)
    monkeypatch.setattr(ensure_workers, "run_launcher", lambda mode: calls.append(("launcher", mode)))
    ensure_workers.main()
    assert calls == ["blocker.py", "site_blocker.py"]


def test_ensure_running_starts_only_when_stopped(monkeypatch):
    started = []
    monkeypatch.setattr(appctl, "dedupe", lambda s, logname="": None)
    monkeypatch.setattr(appctl, "running", lambda s, user_session_only=False: s == "blocker.py")
    assert appctl.ensure_running("blocker.py", "guard.log", start=lambda: started.append("b")) is False
    assert appctl.ensure_running("pc_tracker.py", "guard.log", start=lambda: started.append("p")) is True
    assert started == ["p"]


# ---------- 起動役：知らない起動の仕方（R-L5） ----------
def test_launcher_unknown_mode_does_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher.sys, "argv", ["launcher.py", "evil"])
    monkeypatch.setattr(appctl, "acquire_lock", lambda *a, **k: pytest.fail("ロックを取ってはいけない"))
    launcher.main()
    assert "知らない起動の仕方" in (appctl.LOGS / "launcher.log").read_text(encoding="utf-8")


# ---------- ブロッカー：止めた記録は止められたあとに1回だけ（R-M6） ----------
class _Game:
    def __init__(self, pid, ok=True):
        self.pid, self.ok, self.info = pid, ok, {"name": "steam.exe", "exe": r"C:\Steam\steam.exe"}
        self.terminated = 0

    def terminate(self):
        if not self.ok:
            raise appctl.psutil.AccessDenied(self.pid)
        self.terminated += 1

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def test_blocker_logs_once_per_pid_after_kill(monkeypatch):
    blocker._logged_pids.clear()
    procs = [_Game(10), _Game(11, ok=False)]
    monkeypatch.setattr(blocker.psutil, "process_iter", lambda attrs=None: procs)
    for _ in range(3):   # 見回りが3回あっても
        blocker.kill_blocked(set())
    lines = (appctl.LOGS / "blocked.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and "steam.exe" in lines[0]          # 止められた 10 番だけ、1回
    assert procs[0].terminated == 3
    worker_log = (appctl.LOGS / "workers.log").read_text(encoding="utf-8").splitlines()
    assert len(worker_log) == 1 and "pid=11" in worker_log[0]   # 止められなかった分も1回だけ


def test_blocker_logged_pids_expire():
    blocker._logged_pids.clear()
    assert blocker.log_kill(5, "a.exe", "", now=0) is True
    assert blocker.log_kill(5, "a.exe", "", now=10) is False
    assert blocker.log_kill(5, "a.exe", "", now=blocker.LOGGED_KEEP_SEC + 100) is True   # 番号の使い回し


# ---------- 一覧・定数は policy の1か所（R-unify） ----------
def test_restriction_lists_come_from_policy():
    assert blocker.BUILTIN_BLOCK is policy.GAME_LAUNCHERS and blocker.NEVER_BLOCK is policy.NEVER_BLOCK
    assert site_blocker.BUILTIN_KEYWORDS == list(policy.SITE_ALWAYS_KEYWORDS)
    assert list(policy.SITE_DEFAULT_KEYWORDS)[0] == "YouTube"
    assert stop_guard.policy.UNLOCK_MIN_CHARS == policy.UNLOCK_MIN_CHARS == 60
    src = (appctl.ROOT / "backend" / "app" / "gate_api.py").read_text(encoding="utf-8")
    assert "AI_UNLOCK_MIN_CHARS" not in src and "DEFAULT_KEYWORDS = [" not in src
    assert gate_api.policy is policy


def test_stop_guard_ask_time_normalizes(monkeypatch):
    answers = iter(["25:00", "9:5"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr("builtins.print", lambda *a, **k: None)
    assert stop_guard.ask_time("開始") == "09:05"


def test_diag_import_has_no_side_effects():
    import importlib
    import diag
    importlib.reload(diag)
    assert diag._out is None and not (appctl.LOGS / diag.OUT_NAME).exists()
    assert isinstance(diag, types.ModuleType)


@pytest.fixture()
def user_guard(monkeypatch):
    """ユーザーの権限で動く見守り（ワーカーの起動・launcher は記録するだけ）"""
    calls = []
    monkeypatch.setattr(appctl.VENV_PYW.__class__, "exists", lambda self: True)
    monkeypatch.setattr(appctl, "acquire_lock", lambda name, wait_sec=0: object())
    monkeypatch.setattr(appctl, "is_system", lambda proc=None: False)
    monkeypatch.setattr(appctl, "dedupe", lambda s, logname="": None)
    monkeypatch.setattr(appctl, "ensure_running", lambda s, logname, **k: calls.append(s) or True)
    monkeypatch.setattr(ensure_workers, "handle_request", lambda is_system: None)
    monkeypatch.setattr(ensure_workers, "run_launcher", lambda mode: calls.append(("launcher", mode)))
    return calls


def test_guard_restarts_frontend_when_only_frontend_is_down(user_guard, monkeypatch):
    monkeypatch.setattr(appctl, "read_runtime", lambda: {})
    monkeypatch.setattr(appctl, "backend_alive", lambda: True)
    monkeypatch.setattr(appctl, "frontend_listening_port", lambda: None)
    ensure_workers.main()
    assert ("launcher", "auto") in user_guard
    assert "blocker.py" in user_guard and "site_blocker.py" in user_guard


def test_stop_all_lasts_until_reboot(user_guard, monkeypatch):
    """stop_all.bat all で止めたら本体・画面は起こさない（制限のワーカーは起こす）。PC を再起動したら起こす"""
    monkeypatch.setattr(appctl, "backend_alive", lambda: False)
    monkeypatch.setattr(appctl, "frontend_listening_port", lambda: None)
    monkeypatch.setattr(appctl, "boot_time", lambda: 1000.0)
    monkeypatch.setattr(appctl, "read_runtime", lambda: {"stopped_by_user": True, "stopped_boot": 1000.4})
    ensure_workers.main()
    assert ("launcher", "auto") not in user_guard and "blocker.py" in user_guard
    user_guard.clear()
    monkeypatch.setattr(appctl, "boot_time", lambda: 90000.0)   # 再起動した
    ensure_workers.main()
    assert ("launcher", "auto") in user_guard and "blocker.py" in user_guard


def test_stopped_by_user_old_format_uses_written_time(monkeypatch):
    boot = 1_800_000_000.0
    import time as _t
    before = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(boot - 3600))
    after = _t.strftime("%Y-%m-%d %H:%M:%S", _t.localtime(boot + 3600))
    assert appctl.stopped_by_user({"stopped_by_user": True, "updated": before}, now_boot=boot) is False
    assert appctl.stopped_by_user({"stopped_by_user": True, "updated": after}, now_boot=boot) is True
    assert appctl.stopped_by_user({"stopped_by_user": False}, now_boot=boot) is False


def test_launcher_auto_opens_browser_once_per_boot(monkeypatch):
    opened, rt = [], {}
    monkeypatch.setattr(launcher.sys, "argv", ["launcher.py", "auto"])
    monkeypatch.setattr(appctl.VENV_PY.__class__, "exists", lambda self: True)
    monkeypatch.setattr(appctl, "acquire_lock", lambda name, wait_sec=0: object())
    monkeypatch.setattr(appctl, "read_runtime", lambda: dict(rt))
    monkeypatch.setattr(appctl, "write_runtime", lambda **kw: rt.update(kw) or rt)
    monkeypatch.setattr(appctl, "boot_time", lambda: 5000.0)
    for name in ("ensure_guard_task", "ensure_workers", "ensure_widget", "ensure_notice"):
        monkeypatch.setattr(launcher, name, lambda *a, **k: None)
    monkeypatch.setattr(launcher, "ensure_backend", lambda force_restart=False: 8000)
    monkeypatch.setattr(launcher, "ensure_frontend", lambda api, force_restart=False: 5173)
    monkeypatch.setattr(launcher, "open_browser", lambda: opened.append(1))
    monkeypatch.setattr(appctl, "app_tab_open", lambda: False)
    launcher.main()
    launcher.main()
    assert opened == [1] and rt["browser_boot"] == 5000.0
    monkeypatch.setattr(appctl, "boot_time", lambda: 99999.0)   # 再起動
    launcher.main()
    assert opened == [1, 1]


def test_launcher_does_not_open_second_tab(monkeypatch):
    """アプリのタブがもう開いていれば、start_all.bat でも PC の起動のあとの auto でも新しく開かず、最新にするよう頼む"""
    opened, refreshed, rt = [], [], {}
    monkeypatch.setattr(appctl.VENV_PY.__class__, "exists", lambda self: True)
    monkeypatch.setattr(appctl, "acquire_lock", lambda name, wait_sec=0: object())
    monkeypatch.setattr(appctl, "read_runtime", lambda: dict(rt))
    monkeypatch.setattr(appctl, "write_runtime", lambda **kw: rt.update(kw) or rt)
    monkeypatch.setattr(appctl, "boot_time", lambda: 5000.0)
    for name in ("ensure_guard_task", "ensure_workers", "ensure_widget", "ensure_notice"):
        monkeypatch.setattr(launcher, name, lambda *a, **k: None)
    monkeypatch.setattr(launcher, "ensure_backend", lambda force_restart=False: 8000)
    monkeypatch.setattr(launcher, "ensure_frontend", lambda api, force_restart=False: 5173)
    monkeypatch.setattr(launcher, "open_browser", lambda: opened.append(1))
    monkeypatch.setattr(appctl, "app_tab_open", lambda: True)
    monkeypatch.setattr(appctl, "request_tab_refresh", lambda: refreshed.append(1) or True)
    for argv in (["launcher.py", "auto"], ["launcher.py"]):
        monkeypatch.setattr(launcher.sys, "argv", argv)
        launcher.main()
    assert opened == [] and refreshed == [1, 1] and rt["browser_boot"] == 5000.0


def test_app_tab_open_waits_for_restored_tab(monkeypatch):
    """本体を起動したばかりなら、タブの知らせを本体の起動から TAB_WAIT_SEC まで待つ。来なければ開く側（False）"""
    answers = iter([{"age_sec": None, "uptime_sec": 3}, {"age_sec": None, "uptime_sec": 4},
                    {"age_sec": 0.5, "uptime_sec": 5}])
    slept = []
    monkeypatch.setattr(appctl, "api_get", lambda path, timeout=3: next(answers))
    assert appctl.app_tab_open(wait_sec=25, sleep=slept.append) is True and slept == [1, 1]
    monkeypatch.setattr(appctl, "api_get", lambda path, timeout=3: {"age_sec": None, "uptime_sec": 30})
    assert appctl.app_tab_open(wait_sec=25, sleep=slept.append) is False
    monkeypatch.setattr(appctl, "api_get", lambda path, timeout=3: {"age_sec": appctl.TAB_ALIVE_SEC + 1, "uptime_sec": 999})
    assert appctl.app_tab_open(sleep=slept.append) is False          # 古い知らせ＝もう閉じた
    monkeypatch.setattr(appctl, "api_get", lambda path, timeout=3: {"age_sec": None, "uptime_sec": 0})
    slept.clear()
    assert appctl.app_tab_open(wait_sec=3, sleep=slept.append) is False and len(slept) <= 8   # 待ち続けない

    def down(path, timeout=3):
        raise OSError("refused")
    monkeypatch.setattr(appctl, "api_get", down)
    assert appctl.app_tab_open(sleep=slept.append) is False          # 本体に聞けない＝今までどおり開く


def test_stop_process_reports_whether_it_ended():
    import psutil

    class P:
        def __init__(self, ends_on):
            self.ends_on, self.calls = ends_on, []

        def terminate(self):
            self.calls.append("terminate")

        def kill(self):
            self.calls.append("kill")

        def wait(self, timeout=None):
            if self.calls[-1] not in self.ends_on:
                raise psutil.TimeoutExpired(timeout)

    assert blocker.stop_process(P({"terminate"}), wait_sec=0) is True
    p = P({"kill"})
    assert blocker.stop_process(p, wait_sec=0) is True and p.calls == ["terminate", "kill"]
    assert blocker.stop_process(P(set()), wait_sec=0) is False   # 強制終了のあとも残っている
