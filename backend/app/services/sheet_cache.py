"""シート（Google スプレッドシート）の写しと、その日の写し（2026-12-03 スプレッドシート連携 第2段階）。読み書きの道具だけ。

シートが唯一の正。アプリが持つのは写しだけ（Apps Script を呼ぶのは sheet_sync。ここは呼ばない）：
- 写し：backend/data/sheet_cache.json。sheet_sync が Apps Script の sheet_app_view の返事を置く
  （50〜100KB になりうるので、毎回まとめて読まれる settings には入れない。消えても・壊れても、次に読めば戻る）
- その日の写し：settings.sheet_day。1段目（今日やる分）を、その日に最初に読めた形で固定する（決まりは merge_day）
- 状態：settings.sheet_status（最後に読めた時刻・エラー・次に読む時刻・Apps Script の版）
- 送信待ち：settings.sheet_outbox（完了・保留の取り消し・思考メモ。数件で、すぐ消える）
- 問い：settings.sheet_asks（「今日の分が終わりました。全部終わった？」のまだ答えていないもの）
"""
import copy
import json
import logging
import os
import threading

from .. import config

logger = logging.getLogger(__name__)

CACHE_NAME = "sheet_cache.json"
DAY_KEY = "sheet_day"
STATUS_KEY = "sheet_status"
OUTBOX_KEY = "sheet_outbox"
ASKS_KEY = "sheet_asks"

# その日の写しの行が読み取りで見えなくなったとき、画面から外すまで（続けて MISS_HIDE_READS 回、かつ MISS_HIDE_SEC 秒）。
# 外しても朝の値は覚えておき、戻ったら max で入り直す（1回の読み取りの抜け・人の並べ替えの途中で値が下がらない：点検 6）
MISS_HIDE_READS = 3
MISS_HIDE_SEC = 15 * 60
URGENT_REASONS = ("締切が今日", "期限切れ")   # Apps Script の tierOf_ の理由（終わった／終わっていないの2択だけ）

_FILE_LOCK = threading.Lock()


def cache_path():
    return config.DATA_DIR / CACHE_NAME


def load_cache() -> dict | None:
    """写し {fetched_ts, fetched, view}。無い・壊れているときは None（次に読めば戻る：起こりうること 26）"""
    path = cache_path()
    try:
        with _FILE_LOCK:
            raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("シートの写し（%s）を読めません。次に読み直すまで写しなしとして扱います", CACHE_NAME)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("view"), dict):
        return None
    return data


def save_cache(view: dict, fetched_ts: float, fetched: str) -> None:
    """写しを置き換える（一時ファイルに書いてから入れ替える：途中で止まっても壊れた写しを残さない）"""
    path = cache_path()
    tmp = path.with_name(path.name + ".tmp")
    body = json.dumps({"fetched_ts": fetched_ts, "fetched": fetched, "view": view}, ensure_ascii=False)
    with _FILE_LOCK:
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, path)


def tasks_of(cache: dict | None) -> list[dict]:
    view = (cache or {}).get("view") or {}
    return [t for t in view.get("tasks") or [] if isinstance(t, dict) and t.get("id")]


def events_of(cache: dict | None) -> list[dict]:
    view = (cache or {}).get("view") or {}
    return [e for e in view.get("events") or [] if isinstance(e, dict) and e.get("date")]


def task_index(cache: dict | None) -> dict[str, dict]:
    """ID → やること（同じ ID が2行あれば最初の行）"""
    out: dict[str, dict] = {}
    for t in tasks_of(cache):
        out.setdefault(str(t["id"]), t)
    return out


def _max_min(a, b):
    vals = [int(v) for v in (a, b) if isinstance(v, (int, float))]
    return max(vals) if vals else None


def empty_day(date: str) -> dict:
    return {"date": date, "tier1": {}, "order": [], "done_today": [], "asked": []}


def merge_day(old: dict | None, view: dict, now_ts: float = 0.0) -> dict:
    """その日の写しに、いま読めた1段目を合わせる（2026-12-03 計画の「その日の写し」）：
    - 日付（Apps Script の東京の今日）が変わったら作り直す。古い日付の返事では戻さない
    - あとから1段目に入った行は足す
    - 行は消さない。読み取りで見えなかったら数え（miss_n・miss_since）、続けて MISS_HIDE_READS 回かつ MISS_HIDE_SEC 秒
      見えなければ hidden（画面・名前の一致・問いから外す）。戻ったら hidden を外し、値は朝の値と max を取る
      （アプリで完了にしたものは done_today に入れる：呼び出し側）。
      やった時間を足して必要時間が上限を下回っても、その日は1段目に残す
    - 今日の分は max(朝の値, いまの値)：厳しくなる変更はすぐ、緩くなる変更は翌日から（第5段階の考え方に先に合わせる）
    - 名前・区分・締切は、いまの値に直す（シートで直した名前を出す）"""
    date = str(view.get("date") or "")
    if not date:
        return copy.deepcopy(old) if old else empty_day("")
    if old and old.get("date") and str(old["date"]) > date:
        return copy.deepcopy(old)
    day = copy.deepcopy(old) if old and old.get("date") == date else empty_day(date)
    for k in ("tier1", "order", "done_today", "asked"):
        day.setdefault(k, {} if k == "tier1" else [])
    tasks = [t for t in view.get("tasks") or [] if isinstance(t, dict) and t.get("id")]
    present: dict[str, dict] = {}
    for t in tasks:
        present.setdefault(str(t["id"]), t)
    for tid, cur in day["tier1"].items():
        if tid in present:
            continue
        cur["miss_n"] = int(cur.get("miss_n") or 0) + 1
        cur.setdefault("miss_since", now_ts)
        if cur["miss_n"] >= MISS_HIDE_READS and now_ts - float(cur["miss_since"] or 0) >= MISS_HIDE_SEC:
            cur["hidden"] = True
    for tid, t in present.items():
        cur = day["tier1"].get(tid)
        if cur is None and (t.get("tier") != 1 or tid in day["done_today"]):
            continue
        entry = {"name": str(t.get("name") or ""), "category": str(t.get("category") or ""),
                 "due": str(t.get("due") or ""), "due_time": str(t.get("due_time") or ""),
                 "reasons": list(t.get("reasons") or []) if t.get("tier") == 1 else [],
                 "today_min": t.get("today_min") if t.get("tier") == 1 else None}
        if cur is not None:
            entry["today_min"] = _max_min(cur.get("today_min"), entry["today_min"])
            entry["reasons"] = list(dict.fromkeys(list(cur.get("reasons") or []) + entry["reasons"]))
            if tid not in day["order"]:
                day["order"].append(tid)
        else:
            day["order"].append(tid)
        day["tier1"][tid] = entry
    return day


def is_urgent(entry: dict) -> bool:
    return any(r in URGENT_REASONS for r in entry.get("reasons") or [])
