"""PCスクリーンタイム記録（pc_tracker.py）と Windows API の部品（winapi.py）のテスト：
無操作の区切り方・GetTickCount の一周・送れていないセッションの保存と重複・送り直すかの判断"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))
import appctl  # noqa: E402
import pc_tracker  # noqa: E402
import winapi  # noqa: E402


def test_tick_diff_survives_wraparound():
    assert winapi.tick_diff_ms(5000, 2000) == 3000
    # 49.7日で 0 に戻った直後でも、差は正しい
    assert winapi.tick_diff_ms(1000, 0xFFFFFFFF - 999) == 2000
    assert winapi.kernel32.GetTickCount.restype is winapi.wintypes.DWORD
    assert winapi.idle_seconds() >= 0


def _tracker(tmp_path, send=None):
    return pc_tracker.Tracker(pending_file=tmp_path / "pending.json", send=send or (lambda batch: None))


def test_idle_closes_at_last_input(tmp_path):
    t = _tracker(tmp_path)
    t.step(1000.0, ("code.exe", "a.py"), idle=0)
    t.step(1400.0, None, idle=350)   # 1050 に最後の操作 → 無操作の 350 秒は数えない
    assert t.current is None
    assert [(s["start_ts"], s["end_ts"]) for s in t.buffer] == [(1000.0, 1050.0)]
    # 始めてすぐ離席したら（10秒未満）記録しない
    t.step(2000.0, ("code.exe", "a.py"), idle=0)
    t.step(2400.0, None, idle=399)
    assert len(t.buffer) == 1


def test_switch_and_checkpoint(tmp_path):
    t = _tracker(tmp_path)
    t.step(0.0, ("a.exe", "x"), idle=0)
    t.step(5.0, ("b.exe", "y"), idle=0)          # 5秒で切り替え：ノイズとして捨てる
    t.step(100.0, ("c.exe", "z"), idle=0)
    t.step(100.0 + pc_tracker.CHECKPOINT_SEC, ("c.exe", "z"), idle=0)   # 長い区間は区切る
    assert [(s["app"], s["start_ts"]) for s in t.buffer] == [("b.exe", 5.0), ("c.exe", 100.0)]
    assert t.current["start"] == 100.0 + pc_tracker.CHECKPOINT_SEC


def test_pending_persisted_and_deduplicated(tmp_path):
    def down(batch):
        raise OSError("本体が止まっている")

    t = _tracker(tmp_path, send=down)
    t.step(0.0, ("a.exe", "x"), idle=0)
    t.step(60.0, ("b.exe", "y"), idle=0)
    t.flush()
    assert len(t.buffer) == 1
    # 強制終了されても、次の起動でファイルから読み直す。同じセッション（始めた時刻＋アプリ）は1つだけ
    t2 = _tracker(tmp_path, send=down)
    assert t2.buffer == t.buffer
    t2._add(dict(t.buffer[0]))
    assert len(t2.buffer) == 1
    sent = []
    t3 = _tracker(tmp_path, send=sent.append)
    t3.flush()
    assert len(sent) == 1 and t3.buffer == []
    assert _tracker(tmp_path).buffer == []


def test_rejected_batch_is_dropped_but_network_error_kept(tmp_path):
    def reject(batch):
        raise appctl.ApiError(422, "bad")

    t = _tracker(tmp_path, send=reject)
    t.step(0.0, ("a.exe", "x"), idle=0)
    t.step(60.0, None, idle=0)
    t.flush()
    assert t.buffer == []
    assert pc_tracker.should_retry(OSError("x"))
    assert pc_tracker.should_retry(appctl.ApiError(503))
    assert not pc_tracker.should_retry(appctl.ApiError(400))


def test_broken_pending_file_is_empty(tmp_path):
    (tmp_path / "pending.json").write_text("{壊れ", encoding="utf-8")
    assert _tracker(tmp_path).buffer == []


def test_only_the_rejected_item_is_dropped(tmp_path):
    """まとめて送った中に1件だけ受け付けられない行があっても、捨てるのはその1件だけ"""
    sent = []

    def send(batch):
        if any(s["app"] == "bad.exe" for s in batch):
            raise appctl.ApiError(422, "bad")
        sent.extend(batch)

    t = _tracker(tmp_path, send=send)
    rows = [{"start_ts": float(i), "end_ts": float(i) + 30, "app": "bad.exe" if i == 3 else f"a{i}.exe",
             "title": ""} for i in range(7)]
    t.buffer = list(rows)
    t.flush()
    assert t.buffer == []
    assert sorted(s["app"] for s in sent) == sorted(r["app"] for r in rows if r["app"] != "bad.exe")


def test_split_stops_when_backend_goes_down(tmp_path):
    calls = []

    def send(batch):
        calls.append(len(batch))
        if len(calls) == 1:
            raise appctl.ApiError(422, "bad")
        raise OSError("down")

    t = _tracker(tmp_path, send=send)
    t.buffer = [{"start_ts": float(i), "end_ts": float(i) + 30, "app": f"a{i}.exe", "title": ""} for i in range(4)]
    t.flush()
    assert len(t.buffer) == 4   # 止まっていたら何も捨てない


# ---------- ⏱ 自動のタイマーに送る「いまの PC の様子」（2026-11-19） ----------
def test_pc_state_video_and_game():
    s = {"site_block_list": ["マンガ"], "block_process_list": []}
    st = pc_tracker.pc_state(s, [("chrome.exe", r"C:\Program Files\Google\Chrome\chrome.exe")],
                             ["講義ノート - Google ドキュメント", "(3) すごい動画 - YouTube - Google Chrome"])
    assert st == {"game": False, "video": True, "game_name": ""}
    # NotebookLM の資料名に「YouTube」が入っていても動画サイトにしない（site_blocker と同じ判定）
    st = pc_tracker.pc_state(s, [], ["授業資料（YouTube活用） - NotebookLM - Google Chrome"])
    assert st["video"] is False
    # 裏で常駐する Steam だけならゲームを開いていない。前面に出したら開いている
    procs = [("steam.exe", r"C:\Program Files (x86)\Steam\steam.exe")]
    assert pc_tracker.pc_state(s, procs, [])["game"] is False
    assert pc_tracker.pc_state(s, procs, [], foreground_name="steam.exe")["game"] is True
    game = [("eldenring.exe", r"D:\SteamLibrary\steamapps\common\ELDEN RING\Game\eldenring.exe")]
    assert pc_tracker.pc_state(s, game + procs, []) == {"game": True, "video": False, "game_name": "eldenring.exe"}


def test_state_reporter_rereads_secret_on_403():
    sent = []
    secrets = iter(["old", "new"])

    def send(body, headers):
        sent.append(headers[appctl.WORKER_SECRET_HEADER])
        if headers[appctl.WORKER_SECRET_HEADER] == "old":
            raise appctl.ApiError(403, "古い合言葉")

    r = pc_tracker.StateReporter(send=send, read_secret=lambda: next(secrets))
    assert r.report({"game": False, "video": False, "game_name": ""}) is True
    assert sent == ["old", "new"]
