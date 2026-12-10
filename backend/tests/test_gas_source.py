"""Apps Script（gas/*.gs・gas/appsscript.json）の中身を文字として確かめるテスト
（2026-11-25 フェーズ0、2026-11-30 スプレッドシート連携の第1段階で gas/*.gs 全部に広げた）。
Apps Script は動かさない。本体のモジュールも読まない（計算・口の動きは gas/tests/ の Node のテストが確かめる）。

- 合言葉・シートの ID・メールアドレス・カレンダー ID をコードに書かない（合言葉と SHEET_ID はスクリプト プロパティに置く）
- 外から呼べる関数（名前が「_」で終わらない関数）は決まったものだけ。
  Apps Script では、名前が「_」で終わらない関数はページの google.script.run から誰でも呼べる（合言葉の確かめを通らない）ので、
  入口（doGet・doPost・api・handle）以外の外から呼べる関数は、最初に requireOwner_（持ち主がエディタかトリガーで実行しているか）を通す。
  スマホ用ページ（PHONE_PAGE の文字列）の中の関数はブラウザで動くものなので数えない
- 役ごとの口の表（ROLE_ACTIONS＝シート以外、SHEET_ACTION_NAMES＝PC のシートの口、SHEET_PHONE_ACTIONS＝スマホのシートの口）が
  そろっている。スマホに許す口は決めたものだけ。印の名前は sheet_calendar.gs の定数の1か所だけ
- URL に合言葉を付ける方式（?token=）を使わない
- appsscript.json があり、JSON として読めて、使う権限（oauthScopes）を書いている
- 公開の確認（scripts/publish.py の PATTERNS）に引っかかる文字が gas/ と新しい文書に無い
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import publish

ROOT = Path(__file__).resolve().parents[2]
GAS_DIR = ROOT / "gas"
BRIDGE = GAS_DIR / "gas_bridge.gs"
MANIFEST = GAS_DIR / "appsscript.json"
ENTRY_POINTS = {"doGet", "doPost", "api", "handle"}
# 本人がエディタで実行する関数・トリガーが呼ぶ関数（最初に requireOwner_ を通す）
OWNER_FUNCTIONS = {"setup", "sheetPrepareTabs", "sheetSelfCheck", "sheetImportPreview", "sheetImportConfirm",
                   "sheetMatchPreview", "sheetMatchConfirm", "sheetInstallTriggers", "sheetRemoveTriggers",
                   "sheetSyncTrigger", "sheetSyncResume"}
PC_ONLY_SHEET_ACTIONS = {"task_add_minutes", "task_pending_list", "task_pending_clear", "sheet_cap_set",
                         "sheet_import_preview", "sheet_import_confirm", "sheet_match_preview", "sheet_match_confirm",
                         # 第3部の準備（2026-12-03）
                         "sheet_prepare_tabs", "sheet_self_check", "sheet_triggers_install", "sheet_triggers_remove",
                         "sheet_sync_resume", "sheet_id_set"}
PHONE_SHEET_ACTIONS = {"sheet_today", "sheet_tasks", "sheet_events", "memo_list", "memo_add", "memo_route", "task_complete"}
PHONE_PAGE_ACTIONS = {"get_choices", "timer_start", "timer_stop", "timer_state", "pc_stop", "add"}


def _gs_files() -> list[Path]:
    return sorted(GAS_DIR.glob("*.gs"))


def _source(path: Path = BRIDGE) -> str:
    return path.read_text(encoding="utf-8")


def _server_source(path: Path = BRIDGE) -> str:
    """スマホ用ページ（const PHONE_PAGE = `...`;）の文字列を除いた、サーバーで動く部分"""
    text = _source(path)
    if "const PHONE_PAGE = `" not in text:
        return text
    start = text.index("const PHONE_PAGE = `")
    end = text.index("`", start + len("const PHONE_PAGE = `")) + 1
    return text[:start] + text[end:]


def _all_server_source() -> str:
    return "\n".join(_server_source(p) for p in _gs_files())


def _function_names(text: str) -> list[str]:
    return re.findall(r"^function\s+([A-Za-z0-9_$]+)\s*\(", text, flags=re.MULTILINE)


def _string_list(text: str, start_pattern: str) -> list[str]:
    """`start_pattern` から最初の ] までの '…' を並べる"""
    m = re.search(start_pattern + r"(.*?)\]", text, flags=re.DOTALL)
    assert m, start_pattern
    return re.findall(r"'([A-Za-z0-9_]+)'", m.group(1))


def _role_actions(role: str) -> set[str]:
    return set(_string_list(_source(), rf"\n  {role}: \["))


def test_files_exist():
    names = {p.name for p in _gs_files()}
    assert {"gas_bridge.gs", "sheet_logic.gs", "sheet_store.gs", "sheet_api.gs", "sheet_calendar.gs",
            "sheet_setup.gs"} <= names


def test_page_region_is_found():
    server = _server_source()
    assert "PHONE_PAGE" not in server.replace("createHtmlOutput(PHONE_PAGE)", "")
    assert "withSuccessHandler" not in server   # ページの中の呼び出し（google.script.run）は除けている
    assert "function boot()" not in server


def test_no_token_in_source():
    for p in _gs_files():
        text = _source(p)
        assert not re.search(r"\bconst\s+TOKEN\s*=", text), p.name
        assert not re.search(r"\b(var|let)\s+TOKEN\s*=", text), p.name


def test_no_ids_or_addresses_in_gas():
    """シートの ID（長い英数字）・メールアドレス・カレンダー ID・合言葉らしい文字を書かない"""
    for p in sorted(GAS_DIR.rglob("*")):
        if not p.is_file() or p.suffix not in {".gs", ".json", ".js"}:
            continue
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"[A-Za-z0-9_-]{40,}", _server_source(p) if p.suffix == ".gs" else text), p.name
        assert not re.search(r"[A-Za-z0-9._%+-]+@(gmail|googlemail|group\.calendar\.google)\.com", text), p.name
        assert "docs.google.com/spreadsheets/d/" not in text, p.name
        for rx, label in publish.PATTERNS:
            assert not rx.search(text), f"{p.name}: {label}"


def test_new_docs_pass_publish_patterns():
    """公開の確認（publish.py の形による検出）に、新しい文書が引っかからない（手順書は公開しないが、念のため）"""
    for rel in ("docs/SHEET_SETUP.md", "docs/HANDOFF.md", "CLAUDE.md", "AGENTS.md", ".env.example",
                "docs/SETUP_GOOGLE_SYNC.md", "docs/PHASE0_SETUP.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for rx, label in publish.PATTERNS:
            assert not rx.search(text), f"{rel}: {label}"
        assert not re.search(r"[A-Za-z0-9._%+-]+@gmail\.com", text), rel


def test_sheet_setup_is_not_published():
    assert "docs/SHEET_SETUP.md" in publish.EXCLUDE_FILES
    assert "docs/PHASE0_SETUP.md" in publish.EXCLUDE_FILES


def test_only_known_functions_are_public():
    names = _function_names(_all_server_source())
    assert names, "関数が見つかりません"
    assert len(names) == len(set(names)), "同じ名前の関数がファイルをまたいで2つあります"
    public = {n for n in names if not n.endswith("_")}
    assert public == ENTRY_POINTS | OWNER_FUNCTIONS


def test_owner_functions_check_owner_first():
    """エディタ・トリガー用の関数は、最初の文で requireOwner_ を通す（ページから匿名で呼ばれても何もしない）"""
    text = _all_server_source()
    for name in OWNER_FUNCTIONS:
        m = re.search(rf"^function\s+{name}\s*\([^)]*\)\s*\{{\s*\n\s*(.+)$", text, flags=re.MULTILINE)
        assert m, name
        first = m.group(1)
        assert first.startswith("if (!requireOwner_(") or first.startswith("runEditor_("), f"{name}: {first}"
    assert "if (!requireOwner_()) return;" in re.search(r"function runEditor_\(.*?\n\}", text, flags=re.DOTALL).group(0)


def test_no_nested_top_level_function_styles():
    """関数を変数に入れる書き方（const f = function / アロー関数）で、外から呼べる名前を作らない"""
    server = _all_server_source()
    assert not re.search(r"^(const|let|var)\s+[A-Za-z0-9$]*[A-Za-z0-9$]\s*=\s*(function\b|\([^)]*\)\s*=>|[A-Za-z0-9_$]+\s*=>)",
                         server, flags=re.MULTILINE)


def test_role_actions_match_handlers():
    """役の表に載った口は全部どこかで扱い、シートの口は全部どれかの役に載っている"""
    api = _source(GAS_DIR / "sheet_api.gs")
    sheet_actions = set(_string_list(api, r"const SHEET_ACTION_NAMES = \["))
    phone_sheet = set(_string_list(api, r"const SHEET_PHONE_ACTIONS = \["))
    handled = set(re.findall(r"case '([a-z_]+)':", api))
    assert sheet_actions == handled
    assert "if (role === 'PC') return SHEET_ACTION_NAMES;" in api
    assert "if (role === 'PHONE') return SHEET_PHONE_ACTIONS;" in api
    bridge_handled = set(re.findall(r"if \(action === '([a-z_]+)'\) return", _source()))
    pc, phone, widget = _role_actions("PC"), _role_actions("PHONE"), _role_actions("WIDGET")
    assert widget == set()
    # 合言葉の入れ替え（2026-12-03）は PC だけ。入れ替えの途中の新しい値（PC_NEXT）は確かめだけ
    assert pc == {"sync_events", "list_events", "phone_sync", "token_rotate", "token_confirm"}
    assert _role_actions("PC_NEXT") == {"token_confirm"}
    assert phone == PHONE_PAGE_ACTIONS   # スマホ用ページの6つはそのまま
    assert (pc | phone) <= bridge_handled
    assert not (pc | phone) & sheet_actions   # シートの口は sheet_api.gs の一覧だけに書く（重ねない）
    assert phone_sheet == PHONE_SHEET_ACTIONS
    assert phone_sheet <= sheet_actions
    assert not phone_sheet & PC_ONLY_SHEET_ACTIONS
    assert PC_ONLY_SHEET_ACTIONS <= sheet_actions
    assert "function roleAllows_(role, action)" in _source()
    assert "sheetActionsFor_(role)" in _source()


def test_tag_names_in_one_place():
    """予定の印の名前（fcsheet・fcsheet_src・sync）は sheet_calendar.gs の定数の1か所だけに書く"""
    for p in _gs_files():
        text = _server_source(p)
        for literal in ("'fcsheet'", "'fcsheet_src'", "'sync'"):
            if p.name == "sheet_calendar.gs":
                assert text.count(literal) == 1, (p.name, literal)
            else:
                assert literal not in text, (p.name, literal)


def test_phone_writes_are_rate_limited():
    writes = set(_string_list(_source(), r"const WRITE_ACTIONS = \["))
    assert {"memo_add", "memo_route", "task_complete"} <= writes
    assert {"add", "timer_start", "timer_stop", "pc_stop"} <= writes


def test_formula_columns_are_protected():
    """数式の列（外れ度）には書かない作り：見出しの名前で守り、appendRow・getLastRow を使わない"""
    logic = _source(GAS_DIR / "sheet_logic.gs")
    assert "const SHEET_FORMULA_HEADERS = ['外れ度'];" in logic
    server = _all_server_source()
    assert ".appendRow(" not in server
    sheet_code = "\n".join(_server_source(p) for p in _gs_files() if p.name.startswith("sheet_"))
    assert "getLastRow()" not in sheet_code.replace("sheet.getLastRow()", "").replace("getLastRow() > 1", "")


def test_page_calls_api():
    text = _source()
    assert ".api(body)" in text
    assert ".handle(body)" not in text


def test_no_token_in_url():
    for p in _gs_files():
        assert "?token=" not in _source(p), p.name


def test_manifest():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert data["timeZone"] == "Asia/Tokyo"
    assert data["runtimeVersion"] == "V8"
    assert data["webapp"] == {"executeAs": "USER_DEPLOYING", "access": "ANYONE_ANONYMOUS"}
    scopes = data["oauthScopes"]
    assert isinstance(scopes, list) and scopes
    assert all(s.startswith("https://www.googleapis.com/auth/") for s in scopes)
    server = _all_server_source()
    if "UrlFetchApp" not in server:
        assert "https://www.googleapis.com/auth/script.external_request" not in scopes
    need = {"CalendarApp": "calendar", "DriveApp": "drive", "SpreadsheetApp": "spreadsheets",
            "ScriptApp.": "script.scriptapp", "Session.get": "userinfo.email"}
    for service, scope in need.items():
        if service in server:
            assert f"https://www.googleapis.com/auth/{scope}" in scopes, service


def test_script_version_is_dated():
    assert re.search(r"const SCRIPT_VERSION = '2026-12-03[a-z]';", _source())


def test_node_tests_pass():
    """gas/tests/ の Node のテスト（計算だけの関数・作りもののシートでの口の動き）。Node が無ければ飛ばす"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node がありません")
    files = [str(p.relative_to(ROOT)) for p in sorted((GAS_DIR / "tests").glob("*.test.js"))]
    assert files
    r = subprocess.run([node, "--test", *files], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
