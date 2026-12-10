"""公開（publish.py）の確認部分のテスト。一時フォルダに作った偽のリポジトリ・DB で確かめる
（本物の公開・GitHub への送信は行わない。git commit / push を呼ぶ main() は使わない）。

- 公開するのは git に記録済みのファイルだけ（まだ記録していないファイルは入れない）
- 拡張子にかかわらず調べる。文字として読めない種類のファイルは止める（安全側）
- Notion のトークンの形・DB に保存された実際の値（JSON の値として読む）を見つける
- 秘密の設定のキーは backend/app/secret_keys.py の1か所だけ
"""
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

import publish
from app import secret_keys, settings_api


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git がありません")
    src = tmp_path / "src"
    dst = tmp_path / "public"
    src.mkdir()
    dst.mkdir()
    _git(src, "init", "-q")
    (src / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (src / "CLAUDE.md").write_text("AI 向け\n", encoding="utf-8")
    _git(src, "add", "app.py", "CLAUDE.md")
    (src / "new_untracked.py").write_text("x = 1\n", encoding="utf-8")   # まだ記録していない
    db_file = tmp_path / "focus_cafe.db"
    monkeypatch.setattr(publish, "SRC", src)
    monkeypatch.setattr(publish, "DST", dst)
    monkeypatch.setattr(publish, "DB_FILE", db_file)
    return src, dst, db_file


def _save_settings(db_file, values: dict):
    con = sqlite3.connect(db_file)
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO settings VALUES (?, ?)",
                    [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()])
    con.commit()
    con.close()


def _put(dst, name, content):
    p = dst / name
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        p.write_bytes(content)
    else:
        p.write_text(content, encoding="utf-8")
    return name


def test_only_tracked_files_are_published(repo):
    assert publish.public_files() == ["app.py"]   # 未記録のファイルと CLAUDE.md（除外）は入らない


def test_clean_files_pass(repo):
    _, dst, _ = repo
    assert publish.scan([_put(dst, "a.py", "x = 1\n"), _put(dst, "logo.png", b"\x89PNG\r\n\x1a\n\x00\x00")]) == []


@pytest.mark.parametrize("text", [
    "token = 'ntn_" + "A" * 40 + "'",
    "token = 'secret_" + "b" * 43 + "'",
    "key = 'AIza" + "c" * 35 + "'",
    "TOKEN_PC = 'fcp_" + "d" * 43 + "'",
    "TOKEN_PHONE = 'fcm_" + "e-_" * 14 + "x'",
    "TOKEN_WIDGET = 'fcw_" + "F" * 43 + "'",
    "https://docs.google.com/spreadsheets/d/" + "1aB_" * 10 + "/edit",
    "cal = 'abc123" + "def" * 10 + "@group.calendar.google.com'",
])
def test_token_shapes_are_found(repo, text):
    _, dst, _ = repo
    assert publish.scan([_put(dst, "conf.txt", text)])


def test_unknown_extension_is_scanned(repo):
    _, dst, _ = repo
    assert publish.scan([_put(dst, "notes.weird", "ntn_" + "Z" * 40)])   # 以前は拡張子で読み飛ばしていた


def test_unreadable_unknown_file_stops(repo):
    _, dst, _ = repo
    problems = publish.scan([_put(dst, "blob.bin", b"\x00\x01\x02\xff\xfe")])
    assert problems and "文字として読めない" in problems[0]


def test_face_model_is_allowed_only_with_the_recorded_hash(repo):
    """顔検出のモデル（文字として読めない）は、記録したハッシュと同じときだけ通す"""
    _, dst, _ = repo
    real = (Path(__file__).resolve().parents[2] / "desktop" / "models" / "face_detection_yunet_2023mar.onnx").read_bytes()
    name = "desktop/models/face_detection_yunet_2023mar.onnx"
    assert publish.scan([_put(dst, name, real)]) == []
    problems = publish.scan([_put(dst, name, real[:-1] + b"\x00")])
    assert problems and "ハッシュ" in problems[0]


def test_cp932_text_is_scanned(repo):
    _, dst, _ = repo
    name = _put(dst, "memo.csv", ("メモ ntn_" + "Q" * 40).encode("cp932"))
    assert publish.scan([name])


def test_saved_values_are_read_as_json(repo):
    _, dst, db_file = repo
    # JSON の文字列としての値（エスケープを含む）を正しく戻して照らし合わせる
    _save_settings(db_file, {"gas_token": 'my"secret\\token', "mail_user": "someone@example.com",
                             "money_api_key": "", "gcal_enabled": True})
    assert sorted(publish.saved_secrets()) == sorted(['my"secret\\token', "someone@example.com"])
    assert publish.scan([_put(dst, "a.js", "const t = 'my\"secret\\\\token'")]) == []   # 書き方が違えば一致しない
    assert publish.scan([_put(dst, "b.js", 'const t = `my"secret\\token`')])
    assert publish.scan([_put(dst, "c.md", "連絡先 someone@example.com")])
    # 文字として読めないファイルの中に値がそのまま入っていても見つける
    assert publish.scan([_put(dst, "d.png", b"\x89PNG\x00" + "someone@example.com".encode())])


def test_pending_gas_token_inside_dict_is_checked(repo):
    """入れ替えの途中の合言葉は {"value", "at"} の形で保存される（gcal_sync.rotate_token）。中の値も照らし合わせる"""
    _, dst, db_file = repo
    _save_settings(db_file, {"gas_token_pending": {"value": "Pend1ngT0kenValue", "at": "2026-12-03 10:00:00"}})
    assert publish.saved_secrets() == ["Pend1ngT0kenValue"]
    assert publish.scan([_put(dst, "e.txt", "x Pend1ngT0kenValue y")])


def test_secret_keys_single_source():
    assert settings_api.SECRET_SETTING_KEYS is secret_keys.SECRET_SETTING_KEYS
    assert set(secret_keys.SECRET_SETTING_KEYS) <= set(publish.SECRET_SETTING_KEYS)
    assert tuple(publish.SECRET_SETTING_KEYS) == secret_keys.PRIVATE_SETTING_KEYS
    from app import notion_client
    assert notion_client.TOKEN_KEY in secret_keys.SECRET_SETTING_KEYS


def test_message_from_environment(repo, monkeypatch):
    """publish.bat は変更内容を環境変数で渡す（記号を含んでも壊れない）。--check は確認だけで記録しない"""
    src, dst, _ = repo
    monkeypatch.setenv(publish.MESSAGE_ENV, "--check")
    monkeypatch.setattr(publish, "prepare_repo", lambda: None)
    calls = []
    real_run = publish.run

    def spy(args, cwd, check=True):
        calls.append(args)
        assert args[:2] != ["git", "commit"] and args[:2] != ["git", "push"]
        return real_run(args, cwd, check)
    monkeypatch.setattr(publish, "run", spy)
    publish.main()
    assert (dst / "app.py").exists()
    assert not (dst / "new_untracked.py").exists()


def test_exclude_list_has_no_stale_entries():
    """公開しないファイルの一覧は、本体の git にある（＝実際に除外が要る）ファイルだけ"""
    tracked = set(subprocess.run(["git", "ls-files"], cwd=publish.SRC, capture_output=True, text=True,
                                 encoding="utf-8").stdout.split())
    assert publish.EXCLUDE_FILES - tracked == set()


# 動かすためだけのファイル（2026-11-19 依頼者の決定：公開は「何を作ったか・どの技術か」を見せるためだけ）
RUN_ONLY_SAMPLES = ["start_all.bat", "stop_all.bat", "restart_all.bat", "scripts/diag.py", "scripts/tailscale_serve.py",
                    "scripts/publish.py", "scripts/publish.bat",
                    "scripts/setup_env.bat", "scripts/harden_files.txt", "tools/import_card_csv.py",
                    "tools/personal/x.py", "docs/REQUIREMENTS.md", "docs/PHONE.md", "docs/SETUP_GOOGLE_SYNC.md",
                    ".env.example"]
KEEP_SAMPLES = ["README.md", "docs/DESIGN.md", "docs/SECURITY.md", "desktop/launcher.py", "desktop/appctl.py",
                "docs/screenshots/home.png"]


def _track(src, names):
    for n in names:
        p = src / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n", encoding="utf-8")
    _git(src, "add", *names)


def test_run_only_files_are_not_published(repo):
    src, _, _ = repo
    _track(src, RUN_ONLY_SAMPLES + KEEP_SAMPLES)
    files = publish.public_files()
    assert not set(RUN_ONLY_SAMPLES) & set(files)
    assert set(KEEP_SAMPLES) <= set(files)


def test_real_repo_public_files_have_no_run_only_files():
    """本物の本体の git で：外したものが入らず、見せたいもの（コード・README・設計・顔検出のモデル）は入る"""
    files = set(publish.public_files())
    assert not {f for f in files if f.startswith(("scripts/", "tools/"))}
    assert not files & publish.EXCLUDE_RUN_ONLY
    assert not {f for f in files if f.endswith(".py") and "/" not in f}   # 直下に .py は置かない（desktop/・scripts/ へ）
    for f in ("README.md", "docs/DESIGN.md", "docs/SECURITY.md", "desktop/launcher.py", "desktop/appctl.py",
              "desktop/ensure_workers.py", "desktop/stop_guard.py", "desktop/webcam_worker.py", "desktop/quick_widget.py",
              "desktop/widget/app.py", "backend/app/main.py", "frontend/src/App.jsx",
              "desktop/models/face_detection_yunet_2023mar.onnx", "desktop/models/LICENSE-face_detection_yunet.txt",
              "docs/screenshots/home.png", "docs/screenshots/today.png", "docs/screenshots/more.png"):
        assert f in files, f


def test_removed_files_disappear_from_public_repo(repo):
    """以前に公開したファイルを対象から外すと、次の公開でコピーから消え、git add -A で削除として記録される。
    公開用フォルダの .git（記録）は残す"""
    src, dst, _ = repo
    _track(src, ["start_all.bat", "scripts/setup_env.bat"])
    _git(dst, "init", "-q")
    _git(dst, "config", "user.email", "t@example.invalid")
    _git(dst, "config", "user.name", "t")
    for n in ("app.py", "start_all.bat", "scripts/setup_env.bat"):   # 前回の公開の状態
        _put(dst, n, "old\n")
    _git(dst, "add", "-A")
    _git(dst, "commit", "-q", "-m", "前回")
    publish.copy_files(publish.public_files())
    assert (dst / ".git").is_dir()
    assert (dst / "app.py").read_text(encoding="utf-8") == "print('hi')\n"
    assert not (dst / "start_all.bat").exists() and not (dst / "scripts").exists()
    _git(dst, "add", "-A")
    status = subprocess.run(["git", "status", "--porcelain"], cwd=dst, capture_output=True, text=True).stdout
    assert "D  start_all.bat" in status and "D  scripts/setup_env.bat" in status
