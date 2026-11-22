"""本体のモジュールの読み込み関係のテスト（2026-11-08 の整理：services 層の導入）。

- 本体（backend/app）の関数の中で、本体のモジュールを読み込まない（循環を関数の中の import で隠さない）
- モジュールどうしの読み込みに循環がない（下の層から順に読める）
- services（判定・規則）は API のモジュール（ルートを持つもの）を読まない
"""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def _modules() -> dict[str, Path]:
    out = {p.stem: p for p in APP.glob("*.py") if p.stem != "__init__"}
    out.update({f"services.{p.stem}": p for p in (APP / "services").glob("*.py") if p.stem != "__init__"})
    return out


def _local_imports(path: Path, mod: str, top_only: bool) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pkg = "services." if mod.startswith("services.") else ""
    nodes = tree.body if top_only else [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    out = []
    for top in nodes:
        for n in ([top] if top_only else ast.walk(top)):
            if isinstance(n, ast.ImportFrom) and n.level >= 1:
                base = n.module or ""
                if n.level == 2 or (pkg == "" and base == "services"):
                    prefix = "" if n.level == 2 else "services."
                    names = [prefix + a.name for a in n.names] if not base or base == "services" else [base]
                elif pkg:
                    names = [pkg + a.name for a in n.names] if not base else [pkg + base]
                else:
                    names = [a.name for a in n.names] if not base else [base.split(".")[0]]
                out += [(x, n.lineno) for x in names]
    return out


def test_no_function_level_imports_of_app_modules():
    bad = []
    for mod, path in _modules().items():
        bad += [f"{mod}:{ln} → {x}" for x, ln in _local_imports(path, mod, top_only=False)]
    assert bad == []


def test_no_import_cycles():
    mods = _modules()
    graph = {m: {x for x, _ in _local_imports(p, m, top_only=True) if x in mods} for m, p in mods.items()}
    state: dict[str, int] = {}
    cycle: list[str] = []

    def visit(m, stack):
        state[m] = 1
        for x in graph[m]:
            if state.get(x) == 1:
                cycle.extend(stack[stack.index(x):] + [x])
                return True
            if state.get(x) is None and visit(x, stack + [x]):
                return True
        state[m] = 2
        return False

    for m in graph:
        if state.get(m) is None and visit(m, [m]):
            break
    assert cycle == []


def test_services_do_not_import_api_modules():
    mods = _modules()
    api = {m for m, p in mods.items() if "APIRouter()" in p.read_text(encoding="utf-8")}
    bad = [f"{m} → {x}" for m, p in mods.items() if m.startswith("services.")
           for x, _ in _local_imports(p, m, top_only=True) if x in api]
    assert bad == []
