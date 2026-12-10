"""フォルダの構成（2026-11 の整理：常駐用の .py は desktop/、準備・運用は scripts/）と、切り替えのときの動きのテスト。

- .bat・本体・見守りタスクが指す .py が、今の場所に実際にある
- 見守りタスクの登録が古い場所（C:\\Life_app\\ensure_workers.py）なら launcher が今の場所に登録し直す
  （SYSTEM のタスク＝強化設定は置き換えない：制限を弱めない）
- restart（launcher）・stop_all（stop_guard）が、desktop/ で動いているワーカー・小窓を見つけて止める
  （整理の前の場所で動くものは、PC の再起動の後 0 になったので 2026-11-26 から数えない）
"""
import re
import subprocess
from pathlib import Path

import appctl
import ensure_workers
import launcher
import stop_guard
from app import config, widget_api

ROOT = Path(__file__).resolve().parents[2]


# ---------- 場所 ----------
def test_no_python_files_at_top_level():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout
    assert [f for f in out.splitlines() if "/" not in f and f.endswith(".py")] == []


def test_backend_points_to_desktop():
    assert config.DESKTOP_DIR == appctl.DESKTOP_DIR
    assert (config.DESKTOP_DIR / "appctl.py").is_file()
    assert widget_api.WIDGET_SCRIPT == appctl.DESKTOP_DIR / appctl.WIDGET and widget_api.WIDGET_SCRIPT.is_file()
    assert config.ROOT_DIR == appctl.ROOT


def _bat_targets(path: Path) -> list[Path]:
    """.bat の中の "%~dp0…\\x.py" / "%ROOT%…\\x.py" を実際の場所にして返す"""
    text = path.read_text(encoding="utf-8", errors="replace")
    out = []
    for prefix, rel in re.findall(r'(%~dp0|%ROOT%)([\w\\.-]*?\.py)\b', text):
        base = path.parent if prefix == "%~dp0" else ROOT
        out.append(base / rel.replace("\\", "/"))
    return out


def test_bat_files_point_to_existing_scripts():
    bats = [ROOT / n for n in ("start_all.bat", "stop_all.bat", "restart_all.bat")] + sorted((ROOT / "scripts").glob("*.bat"))
    seen = []
    for bat in bats:
        for target in _bat_targets(bat):
            assert target.is_file(), f"{bat.name}: {target}"
            seen.append((bat.name, target.relative_to(ROOT).as_posix()))
    names = {t for _b, t in seen}
    for must in ("desktop/launcher.py", "desktop/stop_guard.py", "desktop/ensure_workers.py", "desktop/site_blocker.py",
                 "scripts/diag.py", "scripts/publish.py", "scripts/tailscale_serve.py"):
        assert must in names, must


def test_harden_list_protects_desktop_files():
    listed = {x.strip().replace("\\", "/") for x in
              (ROOT / "scripts" / "harden_files.txt").read_text(encoding="utf-8").splitlines()
              if x.strip() and not x.startswith("#")}
    for s in ("blocker.py", "site_blocker.py", "stop_guard.py", "ensure_workers.py", "appctl.py", "launcher.py"):
        assert f"desktop/{s}" in listed and s not in listed


# ---------- 起こすときの場所 ----------
def test_spawned_paths_are_in_desktop(monkeypatch):
    calls = []
    monkeypatch.setattr(appctl, "spawn", lambda args, **k: calls.append(args))
    appctl.start_script("blocker.py")
    appctl.start_notice()
    ensure_workers.run_launcher("auto")
    monkeypatch.setattr(appctl, "running", lambda s, user_session_only=False: False)
    launcher.ensure_widget()
    assert [Path(a[1]) for a in calls] == [appctl.DESKTOP_DIR / "blocker.py", appctl.DESKTOP_DIR / appctl.NOTICE,
                                           appctl.DESKTOP_DIR / "launcher.py", appctl.DESKTOP_DIR / appctl.WIDGET]
    assert all(p.is_file() for p in (Path(a[1]) for a in calls))


def test_diag_request_runs_scripts_diag(tmp_path, monkeypatch):
    f = tmp_path / "_request.txt"
    f.write_text("diag", encoding="utf-8")
    monkeypatch.setattr(ensure_workers, "REQUEST_FILE", f)
    calls = []
    monkeypatch.setattr(appctl, "spawn", lambda args, **k: calls.append(args))
    ensure_workers.handle_request(is_system=False)
    assert Path(calls[0][1]) == appctl.ROOT / "scripts" / "diag.py" and Path(calls[0][1]).is_file()


# ---------- 見守りタスクの登録し直し ----------
def _query_out(command: str, user: str = "PC_User", label: str = "Run As User") -> str:
    return (f"TaskName:                             \\FocusCafe Guard\n"
            f"Task To Run:                          {command}\n"
            f"{label}:                          {user}\n")


def _run_schtasks(monkeypatch, query_rc: int, query_out: str, create_rc: int = 0, encoding: str = "utf-8"):
    calls = []

    def fake_run(args, **k):
        calls.append(args)
        if args[1] == "/Query":
            return subprocess.CompletedProcess(args, query_rc, query_out.encode(encoding), b"")
        return subprocess.CompletedProcess(args, create_rc, b"", b"")
    monkeypatch.setattr(launcher.subprocess, "run", fake_run)
    launcher.ensure_guard_task()
    return [a for a in calls if a[1] != "/Query"]


OLD_COMMAND = rf'"{appctl.VENV_PYW}" "{appctl.ROOT / "ensure_workers.py"}"'


def test_guard_task_old_place_is_registered_again(monkeypatch):
    changes = _run_schtasks(monkeypatch, 0, _query_out(OLD_COMMAND))
    assert len(changes) == 1 and changes[0][1] == "/Create"          # 先に /Delete しない（失敗してもタスクが残る）
    tr = changes[0][changes[0].index("/TR") + 1]
    assert tr == launcher.guard_task_command()
    assert str(appctl.DESKTOP_DIR / "ensure_workers.py") in tr
    assert changes[0][changes[0].index("/SC") + 1] == "MINUTE" and changes[0][changes[0].index("/MO") + 1] == "1"
    assert "/RU" not in changes[0]                                    # 今のユーザー（今の登録と同じ）
    assert "見守りタスクを登録しました" in (appctl.LOGS / "launcher.log").read_text(encoding="utf-8")


def test_guard_task_current_place_is_kept(monkeypatch):
    assert _run_schtasks(monkeypatch, 0, _query_out(launcher.guard_task_command().upper())) == []


def test_guard_task_missing_is_registered(monkeypatch):
    changes = _run_schtasks(monkeypatch, 1, "ERROR: The system cannot find the file specified.")
    assert [c[1] for c in changes] == ["/Create"]


def test_guard_task_old_bat_is_registered_again(monkeypatch):
    changes = _run_schtasks(monkeypatch, 0, _query_out(r"C:\Life_app\ensure_workers.bat"))
    assert [c[1] for c in changes] == ["/Create"]


def test_guard_task_create_failure_is_logged(monkeypatch):
    _run_schtasks(monkeypatch, 0, _query_out(OLD_COMMAND), create_rc=1)
    assert "見守りタスクを登録できません" in (appctl.LOGS / "launcher.log").read_text(encoding="utf-8")


def test_system_guard_task_is_not_replaced(monkeypatch):
    """強化設定の SYSTEM のタスクを通常の権限のタスクで置き換えない（制限を弱めない）。英語・日本語の表示のどちらでも"""
    for label in ("Run As User", "ユーザーとして実行"):
        assert _run_schtasks(monkeypatch, 0, _query_out(OLD_COMMAND, user="SYSTEM", label=label)) == []
    # 窓のない起動では schtasks の表示は日本語（cp932）
    assert _run_schtasks(monkeypatch, 0, _query_out(OLD_COMMAND, user="SYSTEM", label="ユーザーとして実行"),
                         encoding="cp932") == []
    assert len(_run_schtasks(monkeypatch, 0, _query_out(OLD_COMMAND, label="ユーザーとして実行"), encoding="cp932")) == 1
    assert "harden_install.bat" in (appctl.LOGS / "launcher.log").read_text(encoding="utf-8")


# ---------- desktop/ で動いているプロセスを止める（restart・stop_all）。前の場所のものは数えない ----------
class _Proc:
    def __init__(self, pid, script, legacy, python="venv"):
        base = appctl.ROOT if legacy else appctl.DESKTOP_DIR
        exe = str(appctl.VENV_PYW) if python == "venv" else "pythonw"
        self.pid, self._cl = pid, [exe, str(base / script)]

    def cmdline(self):
        return self._cl

    def cwd(self):
        return str(appctl.ROOT)

    def ppid(self):
        return 99999   # 一覧にない親（venv の起動役の親子の組ではない）

    def create_time(self):
        return float(self.pid)


def _processes(monkeypatch):
    """desktop/ のワーカー・小窓・お知らせが動いている（blocker は2つ）。8 はフォルダの整理の前の場所の blocker
    （2026-11-26 に LEGACY_SCRIPT_DIRS を外したので、Life_app のプロセスとして数えない）"""
    procs = [
        _Proc(1, "blocker.py", False), _Proc(2, "site_blocker.py", False), _Proc(3, "pc_tracker.py", False),
        _Proc(4, "webcam_worker.py", False), _Proc(5, "quick_widget.py", False, python="path"),
        _Proc(6, "lock_notice.py", False, python="path"), _Proc(7, "blocker.py", False),
        _Proc(8, "blocker.py", True),
    ]
    monkeypatch.setattr(appctl.psutil, "process_iter", lambda: iter(procs))
    monkeypatch.setattr(appctl, "_self_and_parents", lambda: set())
    stopped = []
    monkeypatch.setattr(appctl, "terminate", lambda ps, logname="", label="": stopped.extend(p.pid for p in ps))
    return stopped


def test_launcher_restart_stops_desktop_processes(monkeypatch):
    stopped = _processes(monkeypatch)
    started = []
    monkeypatch.setattr(appctl, "ensure_running", lambda s, logname, **k: started.append(s))
    launcher.ensure_workers(restart=True)
    assert sorted(stopped) == [1, 2, 3, 4, 7]
    assert started == list(appctl.WORKERS)
    stopped.clear()
    monkeypatch.setattr(appctl, "spawn", lambda args, **k: started.append(args[1]))
    monkeypatch.setattr(appctl, "running", lambda s, user_session_only=False: False)
    launcher.ensure_widget(restart=True)
    assert stopped == [5] and started[-1] == str(appctl.DESKTOP_DIR / appctl.WIDGET)
    stopped.clear()
    launcher.ensure_notice(restart=True)
    assert stopped == [6]


def test_duplicate_is_counted_once_and_oldest_kept(monkeypatch):
    """blocker が2つ動いていれば「動いている」と数え、いちばん古い1つを残して止める（前の場所の 8 には触れない）"""
    stopped = _processes(monkeypatch)
    assert appctl.running("blocker.py") is True
    appctl.dedupe("blocker.py")
    assert stopped == [7]


def test_legacy_place_is_not_counted(monkeypatch):
    """前の場所（アプリのフォルダの直下）の blocker だけなら「動いていない」（見守りが desktop/ のものを起こす）"""
    procs = [_Proc(8, "blocker.py", True)]
    monkeypatch.setattr(appctl.psutil, "process_iter", lambda: iter(procs))
    monkeypatch.setattr(appctl, "_self_and_parents", lambda: set())
    assert appctl.find("script", "blocker.py") == [] and appctl.running("blocker.py") is False


def test_stop_all_stops_locks_only_when_allowed(monkeypatch):
    """stop_all（stop_guard）：解放済みのときはロックも止める。制限中で keep_locks のときは残す"""
    stopped = _processes(monkeypatch)
    monkeypatch.setattr(appctl, "write_runtime", lambda **kw: kw)
    monkeypatch.setattr(appctl, "stop_frontend", lambda log="": None)
    monkeypatch.setattr(appctl, "stop_backend", lambda log="": None)
    stop_guard.kill_all(everything=False)
    assert sorted(stopped) == [1, 2, 7]
    stopped.clear()
    stop_guard.kill_all(everything=True, keep_locks=True)
    assert sorted(stopped) == [3, 4, 5, 6]   # ロック（1・2・7）は残る


def test_stop_guard_still_refuses_while_locked(monkeypatch):
    """制限中は理由なしでは止めない（場所を移しても AI 審査のゲートは同じ）"""
    stopped = _processes(monkeypatch)
    monkeypatch.setattr(stop_guard, "read_state", lambda: (True, False))
    monkeypatch.setattr(stop_guard.sys, "argv", ["stop_guard.py"])
    answers = iter(["q"])
    monkeypatch.setattr("builtins.input", lambda *_a: next(answers))
    monkeypatch.setattr(stop_guard.time, "sleep", lambda s: None)
    stop_guard.main()
    assert stopped == []
