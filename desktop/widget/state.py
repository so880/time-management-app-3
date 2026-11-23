# -*- coding: utf-8 -*-
"""計測中の状態ファイルと、保存してある設定の直し方（Qt を使わない。テストから直接呼べる）

===== 計測中の状態をファイルに残す（2026-11-06） =====
restart_all / stop_all all / 異常終了では小窓が強制終了され closeEvent が走らないため、計測分が消えていた。
計測中は「何を・何秒計測したか」を10秒ごとに保存し、次に起動したときに引き継ぐ。
記録は送る前に pending（送る記録の控え）に置き、本体が受け取ったら外す（送っている途中で強制終了されても失わない。
本体が止まっていたら、応答したときに送り直す）。
終了して「何をやった？」を選んでいる間は、仮の記録（await=True・タスク「勉強」）を pending に置いておく
（選んでいる途中で強制終了されても計測分を失わない。選び終えたら仮の記録を本当の記録に置き換える）。
pending の1件は {"task", "minutes", "at"（計測を終えた時刻。本体へ end_at として送る）}。
"""
import json
import logging
import os
import time

import appctl

from .clock import record_minutes
from .tasks import DEFAULT_TASK

SESSION_FILE = appctl.DATA_DIR / "quick_widget_session.json"
# 最後の保存からこれ以内に起動した＝再起動とみなして計測を続ける。超えたら止まった時点までを記録。
# 値は本体と共通の policy.WIDGET_RESUME_LIMIT_SEC（本体の widget_sessions.CHAIN_GAP_SEC も同じ値を読む）
RESUME_LIMIT_SEC = appctl.import_policy().WIDGET_RESUME_LIMIT_SEC

log = logging.getLogger("quick_widget")


def load():
    """{"session": dict|None, "pending": list}。ファイルがない・壊れているときは空"""
    try:
        with open(SESSION_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {"session": data.get("session"), "pending": list(data.get("pending") or [])}
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        log.warning("計測状態ファイルを読めません（空として続けます）: %s", e)
    return {"session": None, "pending": []}


def write(data):
    """一時ファイルに書いて fsync してから置き換える（書き込み途中・電源断でも壊れたファイルを残さない）"""
    try:
        SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SESSION_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, SESSION_FILE)
    except OSError as e:
        log.error("計測状態ファイルを書けません: %s", e)


def save_running(task, elapsed_sec, now=None, auto=None):
    """計測中：何を・何秒計測したか（と保存した時刻）を残す。auto＝自動の計測の番号（再起動のあとも自動のまま続ける）"""
    data = load()
    data["session"] = {"task": task, "elapsed_sec": elapsed_sec, "last_seen": time.time() if now is None else now}
    if auto:
        data["session"]["auto"] = str(auto)
    write(data)


def clear_running():
    data = load()
    data["session"] = None
    write(data)


def make_record(task, minutes, at):
    return {"task": task or DEFAULT_TASK, "minutes": int(minutes), "at": float(at)}


def add_pending(item):
    """送る記録を控えに置く（本体が受け取ったら remove_sent で外す）"""
    data = load()
    data["pending"].append(item)
    write(data)


def begin_await(minutes, at):
    """終了して何をやったか選ぶ間：計測中の状態を消し、仮の記録（勉強）を残す（強制終了されても失わない）"""
    data = load()
    data["session"] = None
    data["pending"].append({**make_record(DEFAULT_TASK, minutes, at), "await": True})
    write(data)


def settle_await(at, item=None):
    """選び終えた：仮の記録を外し、本当の記録（item。None＝記録しない）に置き換える（1回の書き込みで）"""
    data = load()
    data["pending"] = [x for x in data["pending"] if not (x.get("await") and x.get("at") == at)]
    if item is not None:
        data["pending"].append(item)
    write(data)


def pending_to_send(awaiting, exclude=()):
    """送り直す記録。選んでいる途中（awaiting）なら仮の記録は送らない。exclude（送っている途中）も除く"""
    return [x for x in load()["pending"] if not (awaiting and x.get("await")) and x not in exclude]


def remove_sent(sent):
    """送れた（または本体が受け付けなかった）記録だけ外す。送っている間に別の記録が足されていても消さないよう、
    読み直してから外す"""
    data = load()
    data["pending"] = [x for x in data["pending"] if x not in sent]
    write(data)


def plan_restore(sess, now=None):
    """起動したときの前回の計測の扱い。
    ("resume", 経過秒, タスク)：再起動とみなして続きから（止まっていた数秒〜数分は数えない）
    ("record", 記録 or None)：長く止まっていた（PC の電源断など）。止まった時点までを記録して終える"""
    now = time.time() if now is None else now
    elapsed = max(0, int(sess.get("elapsed_sec") or 0))
    task = sess.get("task")
    last_seen = float(sess.get("last_seen") or 0)
    if 0 <= now - last_seen <= RESUME_LIMIT_SEC:
        return ("resume", elapsed, task)
    if elapsed <= 0:
        return ("record", None)
    # at は「止まった時刻」（最後に保存した時刻）。送った日ではなく、やった日の記録にするため
    return ("record", make_record(task, record_minutes(elapsed), last_seen or now))


# ===== 設定（本体の settings に保存 → 次回起動時も同じ見た目） =====
PREF_DOCK = "quick_widget_dock"
PREF_MINI = "quick_widget_mini_style"
PREF_SCREEN = "quick_widget_screen"   # 置いた画面の名前（複数のモニター。見つからなければ主画面）
# 前の版の quick_widget_shape・quick_widget_theme・quick_widget_compact・湯気の温度 は使わない（読まない）

# 保存する値の名前（置き場所の意味・形は geometry.py）
DOCKS = ["tr", "tl", "tc", "bc", "rm"]   # 右上／左上／上の中央／下の中央／右の中央
DOCK_DEFAULT = "tr"
# ミニ表示は「画面のふち」だけ（普段の見た目が 時間つき／線だけ の2種類。開いたときは同じ板）
MINI_STYLES = ["edge", "edge_thin"]
MINI_STYLE_DEFAULT = "edge"


def migrate_prefs(s):
    """保存されている設定を今の置き場所・ミニ表示に合わせる。(使う値, 保存し直す値) を返す。
    なくなったミニ表示（丸／バー／細い線 など）は既定に戻す。形は置き場所で決まるので保存しない"""
    s = s if isinstance(s, dict) else {}
    changes = {}
    dock = s.get(PREF_DOCK)
    if dock not in DOCKS:
        dock = DOCK_DEFAULT
    mini = s.get(PREF_MINI)
    if mini not in MINI_STYLES:
        if mini is not None:
            changes[PREF_MINI] = MINI_STYLE_DEFAULT
        mini = MINI_STYLE_DEFAULT
    screen = s.get(PREF_SCREEN)
    return {"dock": dock, "mini_style": mini, "screen": screen if isinstance(screen, str) else None}, changes
