"""強化設定（scripts/harden_install.bat）が読み取り専用にするファイルの一覧（scripts/harden_files.txt）のテスト。

- 一覧のファイルはすべてある（名前を変えたら一覧も直す）
- ワーカー（blocker / site_blocker / stop_guard / ensure_workers / lock_notice）が読み込むアプリのファイルは全部入っている
- 解放判定（services.gate）・計測の確認（widget_sessions・sessions）が読み込む本体のモジュールは全部入っている
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_import_graph import _local_imports, _modules  # noqa: E402


def _listed() -> set[str]:
    lines = (ROOT / "scripts" / "harden_files.txt").read_text(encoding="utf-8").splitlines()
    return {x.strip().replace("\\", "/") for x in lines if x.strip() and not x.startswith("#")}


def test_listed_files_exist():
    missing = [f for f in _listed() if not (ROOT / f).exists()]
    assert missing == []


def test_worker_imports_are_listed():
    desktop = ROOT / "desktop"   # 常駐用の .py（ワーカー・起動役）はここにある
    root_mods = {p.stem for p in desktop.glob("*.py")}
    todo = ["blocker", "site_blocker", "stop_guard", "ensure_workers", "lock_notice", "appctl", "launcher"]
    seen = set()
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        for n in ast.walk(ast.parse((desktop / f"{m}.py").read_text(encoding="utf-8"))):
            if isinstance(n, ast.Import):
                todo += [a.name for a in n.names if a.name in root_mods]
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module in root_mods:
                todo.append(n.module)
    assert {f"desktop/{m}.py" for m in seen} - _listed() == set()
    assert "backend/app/policy.py" in _listed()   # ワーカーは appctl.import_policy で読む


def test_restriction_modules_are_listed():
    mods = _modules()
    todo, seen = ["services.gate", "widget_sessions", "sessions", "policy"], set()
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        todo += [x for x, _ in _local_imports(mods[m], m, top_only=True) if x in mods]
    files = {"backend/app/" + m.replace(".", "/") + ".py" for m in seen}
    assert files - _listed() == set()
