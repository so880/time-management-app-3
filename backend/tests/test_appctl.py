r"""起動・停止の共通部品（C:\Life_app\desktop\appctl.py）のテスト：ポートの選び方・runtime.json・プロセスの見分け方"""
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
import appctl  # noqa: E402


def _listen(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", port))
    s.listen(1)
    return s


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_choose_port_skips_used_one():
    base = _free_port()
    rng = range(base, base + 5)
    held = _listen(base)          # 他のアプリが base を使っている
    try:
        assert appctl.choose_port(rng, preferred=base) != base
        assert appctl.choose_port(rng, preferred=base) in rng
    finally:
        held.close()
    assert appctl.choose_port(rng, preferred=base) == base   # 空いたら先頭を使う


def test_runtime_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(appctl, "RUNTIME_FILE", tmp_path / "runtime.json")
    monkeypatch.setattr(appctl, "DATA_DIR", tmp_path)
    assert appctl.backend_url() == "http://127.0.0.1:8000"          # 未記録なら既定
    appctl.write_runtime(backend_port=8003, frontend_port=5175)
    assert appctl.backend_url() == "http://127.0.0.1:8003"
    assert appctl.frontend_url() == "http://localhost:5175"
    appctl.write_runtime(backend_port=1)                              # 範囲外の値は使わない
    assert appctl.backend_port() == 8000


def test_backend_alive_rejects_other_app():
    held = _listen(_free_port())   # 何も返さない別のプログラム
    try:
        assert appctl.backend_alive(held.getsockname()[1], timeout=0.5) is False
    finally:
        held.close()


def test_script_matching_is_exact():
    desk = str(appctl.DESKTOP_DIR).lower()
    cl = rf"c:\venv\pythonw.exe {desk}\site_blocker.py"
    assert appctl._is_script(cl, "", "site_blocker.py") is True
    assert appctl._is_script(cl, "", "blocker.py") is False          # site_blocker を blocker と取り違えない
    other = r"c:\other_app\blocker.py"
    assert appctl._is_script(other, r"c:\other_app", "blocker.py") is False


def test_places():
    """常駐用の .py は desktop/、アプリのフォルダ（logs・backend の基準）はその1つ上"""
    assert appctl.DESKTOP_DIR.name == "desktop"
    assert appctl.ROOT == appctl.DESKTOP_DIR.parent
    assert appctl.BACKEND_DIR == appctl.ROOT / "backend" and appctl.FRONTEND_DIR == appctl.ROOT / "frontend"
    assert appctl.RUNTIME_FILE == appctl.ROOT / "backend" / "data" / "runtime.json"
    for s in appctl.WORKERS + (appctl.WIDGET, appctl.NOTICE, "launcher.py", "ensure_workers.py", "stop_guard.py"):
        assert (appctl.DESKTOP_DIR / s).is_file(), s
        assert not (appctl.ROOT / s).exists(), s


# 今の場所（desktop/）と、フォルダの整理（2026-11）の前の場所で起動したプロセスのコマンドライン（venv の pythonw と PATH の pythonw）
def _cmdlines(script):
    root = str(appctl.ROOT).lower()
    desk = str(appctl.DESKTOP_DIR).lower()
    venv = str(appctl.VENV_PYW).lower()
    return {
        "new": f"{venv} {desk}\\{script}",
        "legacy": f"{venv} {root}\\{script}",
        "new_path_python": f"pythonw {desk}\\{script}",
        "legacy_path_python": f"pythonw {root}\\{script}",
    }


def test_script_matching_desktop_only():
    """desktop/ で動いているワーカー・小窓を見つける。フォルダの整理の前の場所（アプリのフォルダの直下）は、
    PC の再起動の後に 0 になったので数えない（2026-11-26 に LEGACY_SCRIPT_DIRS を外した）"""
    for script in appctl.WORKERS + appctl.LOCK_WORKERS + (appctl.WIDGET, appctl.NOTICE):
        cls = _cmdlines(script)
        assert appctl._is_script(cls["new"], "", script) is True, script
        assert appctl._is_script(cls["new_path_python"], "", script) is True, script
        assert appctl._is_script(cls["legacy"], "", script) is False, script
        assert appctl._is_script(cls["legacy_path_python"], "", script) is False, script
    # 取り違えない：site_blocker を blocker と数えない
    for cl in _cmdlines("site_blocker.py").values():
        assert appctl._is_script(cl, "", "blocker.py") is False
    # 別のフォルダ（worktree・他のアプリ）の同じ名前は数えない
    for cl in (r"c:\venv\pythonw.exe c:\other_app\desktop\blocker.py", r"c:\venv\pythonw.exe c:\other_app\blocker.py"):
        assert appctl._is_script(cl, "", "blocker.py") is False


def test_script_matching_relative_start():
    """相対パスの起動：作業フォルダが desktop なら "blocker.py"、アプリのフォルダなら "desktop\\blocker.py" を数える。
    アプリのフォルダの "blocker.py"（前の場所）・ほかの作業フォルダは数えない"""
    root = str(appctl.ROOT).lower()
    desk = str(appctl.DESKTOP_DIR).lower()
    assert appctl._is_script("pythonw.exe blocker.py", desk, "blocker.py") is True
    assert appctl._is_script("pythonw.exe desktop\\blocker.py", root, "blocker.py") is True
    assert appctl._is_script("pythonw.exe blocker.py", root, "blocker.py") is False
    assert appctl._is_script("pythonw.exe blocker.py", r"c:\other_app", "blocker.py") is False
    assert appctl._is_script("pythonw.exe site_blocker.py", desk, "blocker.py") is False
    assert appctl._is_script("pythonw.exe desktop\\site_blocker.py", root, "blocker.py") is False


def test_find_sees_only_desktop_processes(monkeypatch):
    """find・roots・running・stop_scripts が desktop/ のワーカーを見つけ、前の場所のものは数えない（偽のプロセス一覧で）"""
    cls = _cmdlines("blocker.py")

    class FakeProc:
        def __init__(self, pid, cl, ppid=1):
            self.pid, self._cl, self._ppid = pid, cl.split(" "), ppid

        def cmdline(self):
            return self._cl

        def cwd(self):
            return str(appctl.ROOT)

        def ppid(self):
            return self._ppid

        def create_time(self):
            return float(self.pid)

    procs = [FakeProc(101, cls["legacy"]), FakeProc(102, cls["new"]),
             FakeProc(103, rf"c:\venv\pythonw.exe {str(appctl.DESKTOP_DIR).lower()}\site_blocker.py")]
    monkeypatch.setattr(appctl.psutil, "process_iter", lambda: iter(procs))
    monkeypatch.setattr(appctl, "_self_and_parents", lambda: set())
    found = appctl.find("script", "blocker.py")
    assert [p.pid for p in found] == [102]
    assert [p.pid for p in appctl.roots(found)] == [102]
    assert appctl.running("blocker.py") is True
    stopped = []
    monkeypatch.setattr(appctl, "terminate", lambda ps, logname, label: stopped.extend(p.pid for p in ps))
    appctl.stop_scripts(appctl.LOCK_WORKERS)
    assert sorted(stopped) == [102, 103]


def test_backend_and_frontend_matching_only_ours():
    be = str(appctl.BACKEND_DIR).lower()
    fe = str(appctl.FRONTEND_DIR).lower()
    assert appctl._is_backend("python.exe -m fastapi run app/main.py", be) is True
    assert appctl._is_backend("python.exe -m pytest", be) is False   # テストの実行は止めない
    assert appctl._is_backend("python.exe -m fastapi run app/main.py", r"c:\financeapp\backend") is False
    assert appctl._is_frontend("node vite.js --port 5173", fe) is True
    assert appctl._is_frontend(r"node c:\financeapp\frontend\node_modules\vite\bin\vite.js",
                               r"c:\financeapp\frontend") is False  # 他のアプリの Vite は止めない


def test_log_rotates_when_too_big(tmp_path, monkeypatch):
    monkeypatch.setattr(appctl, "LOGS", tmp_path)
    monkeypatch.setattr(appctl, "LOG_MAX_BYTES", 200)
    for i in range(40):
        appctl.log("blocked.log", f"止めました {i:03d} " + "x" * 20)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["blocked.log", "blocked.log.1", "blocked.log.2", "blocked.log.3"]
    assert all(p.stat().st_size < 400 for p in tmp_path.iterdir())
    assert "039" in (tmp_path / "blocked.log").read_text(encoding="utf-8")


def test_log_keeps_writing_when_rotation_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(appctl, "LOGS", tmp_path)
    monkeypatch.setattr(appctl, "LOG_MAX_BYTES", 10)

    def busy(*a, **k):
        raise PermissionError("使用中")
    monkeypatch.setattr(appctl.os, "replace", busy)
    appctl.log("guard.log", "1")
    appctl.log("guard.log", "2" * 20)
    appctl.log("guard.log", "3")
    assert (tmp_path / "guard.log").read_text(encoding="utf-8").count("\n") == 3
