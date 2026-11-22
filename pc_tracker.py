# -*- coding: utf-8 -*-
"""PCスクリーンタイム自動記録（常駐ワーカー）。

最前面ウィンドウの「アプリ名＋ウィンドウタイトル」を5秒ごとに監視し、
同じ画面を見続けた区間を1セッションとして本体API（POST /api/pc/sessions）へ送る。
データはローカルのSQLiteにのみ保存され、外部には送信しない。

- 5分以上無操作（アイドル）になったら、最後に操作した時刻でセッションを閉じる（無操作の5分は数えない）
- 10秒未満の切り替えはノイズとして捨てる
- まだ送れていないセッションは backend/data/pc_tracker_pending.json に残す（本体が止まっている間・
  このワーカーが強制終了されても失わない）。同じセッション（始めた時刻＋アプリ）は1回だけ送る
- 本体が「受け付けない」と返したとき（4xx）は分けて送り直し、受け付けないセッションだけをログに残して捨てる。
  つながらないときは残して送り直す
- 起動・停止：launcher.py / ensure_workers.py が venv の pythonw で起こす（窓なし）。止めるのは stop_all.bat all
- ログ：logs/pc_tracker.log（大きくなったら回す）

⏱ 自動のタイマー（2026-11-19 依頼者の決定）のために、約10秒ごとに「いまの PC の様子」も本体へ送る
（POST /api/autotimer/pc。ワーカーの合言葉つき）。送るのは「ゲームを開いているか」「動画サイトが開いているか」と
ゲームの名前だけで、ウィンドウのタイトルは送らない。判定はワーカーと同じもの（写しを作らない）：
ゲーム＝blocker.is_target に当たるプロセス（裏で常駐するランチャーだけなら開いていない：policy.autotimer_game_open）、
動画サイト＝開いているウィンドウのタイトルが site_blocker のキーワード（制限のサイト。YouTube など）に当たる
"""
import json
import os
import time

import psutil

import appctl
import blocker        # ゲームの判定（is_target・block_names）を共有する
import site_blocker   # 制限のサイトの判定（site_keywords・title_hits・norm）を共有する
import winapi

policy = appctl.import_policy()

POLL_SEC = 5            # 監視間隔
IDLE_LIMIT_SEC = 300    # これ以上無操作なら「離席」とみなす
MIN_SESSION_SEC = 10    # これ未満のセッションは記録しない
FLUSH_EVERY_SEC = 30    # サーバーへ送る間隔
CHECKPOINT_SEC = 600    # 長いセッションはこの長さで区切って保存（強制終了対策）
MAX_BUFFER = 2000       # サーバー停止時に溜める上限
TITLE_MAX = 200
PENDING_FILE = appctl.DATA_DIR / "pc_tracker_pending.json"
REPORT_SEC = policy.AUTOTIMER_PC_REPORT_SEC   # いまの PC の様子を送る間隔
STATE_SETTING_KEYS = tuple(dict.fromkeys(blocker.SETTING_KEYS + site_blocker.SETTING_KEYS))

log = appctl.get_logger("pc_tracker", "pc_tracker.log")


def foreground():
    """最前面ウィンドウの (アプリ名, タイトル)。取得できなければ None"""
    hwnd = winapi.foreground_window()
    if not hwnd:
        return None
    title = winapi.window_title(hwnd)
    try:
        app = psutil.Process(winapi.window_pid(hwnd)).name()
    except (psutil.Error, ValueError):
        app = "unknown"
    return app, title


def pc_state(settings: dict, procs, titles, foreground_name: str = "") -> dict:
    """いまの PC の様子 {"game", "video", "game_name"}（自動のタイマー用）。
    procs＝[(プロセスの名前, 実行ファイルの場所)]、titles＝開いているウィンドウのタイトル、foreground_name＝前面のプロセスの名前"""
    names = blocker.block_names(settings)
    games = []
    for name, exe in procs:
        if name and blocker.is_target(name, exe or "", names) and name.lower() not in games:
            games.append(name.lower())
    game = policy.autotimer_game_open(games, foreground_name)
    keywords = site_blocker.site_keywords(settings)
    video = any(site_blocker.title_hits(site_blocker.norm(t), keywords) for t in titles if t)
    shown = ""
    if game:
        fg = (foreground_name or "").lower()
        shown = fg if fg in games else next((g for g in games if g not in policy.AUTOTIMER_BACKGROUND_LAUNCHERS), "")
    return {"game": game, "video": video, "game_name": shown}


def running_processes():
    """[(名前, 実行ファイルの場所)]（読めないものは場所を空に）"""
    out = []
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            out.append((proc.info.get("name") or "", proc.info.get("exe") or ""))
        except (psutil.Error, OSError):
            continue
    return out


class StateReporter:
    """いまの PC の様子を本体へ送る（合言葉つき。本体が 403 を返したら合言葉を読み直す＝本体の再起動で変わる）"""

    def __init__(self, send=None, read_secret=appctl.read_worker_secret):
        self.secret = ""
        self.read_secret = read_secret
        self.send = send or (lambda body, headers: appctl.api_post("/api/autotimer/pc", body, timeout=3,
                                                                   headers=headers))
        self.settings = {}

    def report(self, state: dict) -> bool:
        for attempt in (0, 1):
            if not self.secret:
                self.secret = self.read_secret()
            try:
                self.send(state, {appctl.WORKER_SECRET_HEADER: self.secret})
                return True
            except appctl.ApiError as e:
                if e.status == 403 and attempt == 0:
                    self.secret = ""
                    continue
                return False
            except (OSError, ValueError):
                return False   # 本体が止まっている：次の回に送る（古い様子は送り直さない）
        return False

    def step(self) -> bool:
        fresh = appctl.read_settings(STATE_SETTING_KEYS)
        if fresh is not None:
            self.settings = fresh
        fg = foreground()
        try:
            titles = winapi.visible_window_titles()
        except Exception as e:
            log.warning("開いているウィンドウを読めません: %s", e)
            titles = []
        state = pc_state(self.settings, running_processes(), titles, fg[0] if fg else "")
        return self.report(state)


def should_retry(err: Exception) -> bool:
    """送れなかったときに、あとで送り直すか。本体が受け付けないと返した（4xx）ものは送り直さない"""
    return not (isinstance(err, appctl.ApiError) and 400 <= err.status < 500)


class Tracker:
    """セッションの区切り方と、送れていないセッションの保存・送信（時刻・前面・無操作は外から渡せる＝テスト用）"""

    def __init__(self, pending_file=PENDING_FILE, send=None):
        self.pending_file = pending_file
        self.send = send or (lambda batch: appctl.api_post("/api/pc/sessions", {"sessions": batch}, timeout=5))
        self.current = None   # {"app", "title", "start"}
        self.buffer = []
        self._full_logged = False
        self._load()

    # ---- 送れていないセッションのファイル ----
    def _load(self):
        try:
            with open(self.pending_file, encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("sessions") if isinstance(data, dict) else None
            for s in items or []:
                if isinstance(s, dict) and {"start_ts", "end_ts", "app"} <= s.keys():
                    self._add(s, save=False)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("送れていないセッションのファイルを読めません（空として続けます）: %s", e)

    def _save(self):
        """書き込み途中で落ちても壊れたファイルを残さない（一時ファイル → fsync → 置き換え）"""
        try:
            self.pending_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.pending_file.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"sessions": self.buffer}, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.pending_file)
        except OSError as e:
            log.warning("送れていないセッションを保存できません: %s", e)

    def _add(self, seg, save=True):
        key = (seg["start_ts"], seg["app"])
        if any((s["start_ts"], s["app"]) == key for s in self.buffer):
            return   # 同じセッションは1回だけ
        if len(self.buffer) >= MAX_BUFFER:
            if not self._full_logged:
                log.warning("送れていないセッションが %d 件に達したので、新しいものを捨てます", MAX_BUFFER)
                self._full_logged = True
            return
        self.buffer.append(seg)
        if save:
            self._save()

    # ---- 区切り方 ----
    def close_current(self, end: float) -> None:
        cur, self.current = self.current, None
        if cur is not None and end - cur["start"] >= MIN_SESSION_SEC:
            self._add({"start_ts": cur["start"], "end_ts": end, "app": cur["app"], "title": cur["title"][:TITLE_MAX]})

    def step(self, now: float, fg, idle: float) -> None:
        """1回分の観察。fg = (アプリ名, タイトル) or None、idle = 無操作の秒数"""
        if idle > IDLE_LIMIT_SEC:
            # 離席：最後に操作した時刻で閉じる（無操作の間は数えない）
            if self.current is not None:
                self.close_current(max(self.current["start"], now - idle))
            return
        if fg is None:
            self.close_current(now)
            return
        app, title = fg
        cur = self.current
        if cur is None:
            self.current = {"app": app, "title": title, "start": now}
        elif cur["app"] != app or cur["title"] != title or now - cur["start"] >= CHECKPOINT_SEC:
            # 画面が変わった／長時間同じ画面（一旦区切って保存し、続きを新しいセッションに）
            self.close_current(now)
            self.current = {"app": app, "title": title, "start": now}

    def _send_part(self, part: list) -> tuple[list, bool]:
        """part を送る。戻り値＝(片づいた行, 本体が止まっているか)。
        本体が受け付けない（4xx）ときは半分ずつに分けて送り直し、受け付けない行だけを捨てる
        （1件の不正な行のために、まとめて溜めた他の行を捨てない）"""
        try:
            self.send(part)
            return part, False
        except Exception as e:   # ApiError / OSError / ValueError（返事が JSON でない）
            if should_retry(e):
                return [], True   # 本体が止まっている：残して次回に送り直す
            if len(part) == 1:
                log.error("本体がセッションを受け付けませんでした（この1件を捨てます）: %s / %s", part[0], e)
                return part, False
        mid = len(part) // 2
        done, down = self._send_part(part[:mid])
        if down:
            return done, True
        done2, down = self._send_part(part[mid:])
        return done + done2, down

    def flush(self) -> None:
        if not self.buffer:
            return
        done_rows, _down = self._send_part(list(self.buffer))
        if not done_rows:
            return
        done = {(s["start_ts"], s["app"]) for s in done_rows}
        self.buffer = [s for s in self.buffer if (s["start_ts"], s["app"]) not in done]
        self._save()


def main():
    log.info("PCスクリーンタイム記録を開始しました")
    tracker = Tracker()
    reporter = StateReporter()
    last_flush = time.time()
    last_report = 0.0
    while True:
        now = time.time()
        idle = winapi.idle_seconds()
        tracker.step(now, None if idle > IDLE_LIMIT_SEC else foreground(), idle)
        if now - last_flush >= FLUSH_EVERY_SEC:
            tracker.flush()
            last_flush = now
        if now - last_report >= REPORT_SEC:
            last_report = now
            try:
                reporter.step()
            except Exception:
                log.exception("いまの PC の様子を送れませんでした（次の回にまた送ります）")
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log.exception("pc_tracker が止まりました")
        raise
