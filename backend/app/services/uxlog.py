"""画面の操作の記録（UX ログ）の保存：形の確認・上限・日ごとのファイル・古い日の削除（2026-12-03）。

何のためか：押した所・カーソルの位置・困りごとの合図（連打・押しても何も起きない・エラー・すぐ戻る往復）を記録し、
使いにくい所を見つけて画面を直す（分析は services/uxlog_analysis.py、説明は docs/UXLOG.md）。

決まり
- 既定はオフ。settings `uxlog_enabled` が true（真偽値の true だけ）のときだけ受ける。オフはいつでも
- 置き場所は backend/data/uxlog/YYYY-MM-DD.jsonl（1行1件）。backend/data は git と公開の対象外（.gitignore）。
  ファイル名は本体の今日の日付だけで作り、外から来た文字は使わない
- 受け取った1件は、種類ごとに決めた項目だけを組み立て直して保存する（知らない項目＝入力した文字などは捨てる）。
  部品の表示の文は保存しない（本人が書いたやること・習慣・予定などの名前が入るため。画面も送らない）。
  部品は data-ux の名前（決まった文字の id）とクラスの短い道で見分ける
- 上限：1回の送信の大きさ MAX_BODY_BYTES・件数 MAX_EVENTS_PER_BATCH、1件の長さ MAX_LINE_BYTES、
  1日の件数 MAX_EVENTS_PER_DAY・ファイルの大きさ MAX_FILE_BYTES。超えた分は捨てる
- 古い日のファイルは今日を含めて KEEP_DAYS 日分だけ残す（書くときに1日1回消す）
"""
import json
import re
import threading
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .. import clock, config

KEY_ENABLED = "uxlog_enabled"
KEEP_DAYS = 30
MAX_BODY_BYTES = 64 * 1024
MAX_EVENTS_PER_BATCH = 300
MAX_LINE_BYTES = 4096
MAX_EVENTS_PER_DAY = 20000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_MOVE_POINTS = 150
MAX_COORD = 20000         # 画面の中の位置・大きさ（px）
MAX_CLOCK_SKEW_MS = 2 * 24 * 3600 * 1000   # 画面の時計と本体の時計のずれの許容（これより離れた時刻は捨てる）

KINDS = ("click", "moves", "scroll", "screen", "error", "goal")

_SCREEN_RE = re.compile(r"^[a-z][a-z0-9_-]{0,30}(/[a-z0-9_-]{1,30})?$")
_SID_RE = re.compile(r"^[A-Za-z0-9]{6,24}$")
_UX_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,40}$")
_TAG_RE = re.compile(r"^[a-z][a-z0-9-]{0,15}$")
_ROLE_RE = re.compile(r"^[a-z]{1,20}$")
_CLS_RE = re.compile(r"^[A-Za-z0-9_. >-]{1,80}$")
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_SEG_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl$")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
ERROR_KINDS = ("api", "js", "promise")

_lock = threading.Lock()
_mem: dict = {"day": "", "count": 0, "size": 0, "pruned": ""}


def reset_memory() -> None:
    with _lock:
        _mem.update(day="", count=0, size=0, pruned="")


def log_dir() -> Path:
    """記録の置き場所（backend/data/uxlog。config.DATA_DIR を呼ぶたびに読む：テストは一時フォルダに向ける）"""
    return Path(config.DATA_DIR) / "uxlog"


def enabled(value) -> bool:
    """設定の値がオンか（真偽値の true だけ。文字や数はオフ扱い＝安全側）"""
    return value is True


# ---------- 形の確認 ----------
def _int(v, lo: int, hi: int) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if v != v or v < lo or v > hi:   # NaN も外す
        return None
    return int(v)


def _str(v, pattern: re.Pattern) -> str | None:
    return v if isinstance(v, str) and pattern.match(v) else None


def normalize_api_path(v) -> str:
    """API の道を、中身（番号・名前・日付）を含まない形にする：/api/life/events/12/done → /api/life/events/:x/done。
    問い合わせ（?以降）は捨てる。/api/ で始まらなければ空"""
    if not isinstance(v, str):
        return ""
    try:
        path = urlsplit(v.strip()[:500]).path
    except ValueError:
        return ""
    if not path.startswith("/api/"):
        return ""
    segs = [s for s in unquote(path).split("/")[2:] if s][:10]
    return "/api/" + "/".join(s if _SEG_RE.match(s) else ":x" for s in segs)


def sanitize_event(raw, sid: str, now_ms: int) -> dict | None:
    """1件を確かめて、保存する形に組み立て直す。おかしければ None"""
    if not isinstance(raw, dict):
        return None
    k = raw.get("k")
    if k not in KINDS:
        return None
    t = _int(raw.get("t"), 0, 10 ** 14)
    s = _str(raw.get("s"), _SCREEN_RE)
    if t is None or s is None or abs(t - now_ms) > MAX_CLOCK_SKEW_MS:
        return None
    ev: dict = {"t": t, "k": k, "s": s, "sid": sid}
    if k in ("click", "moves", "scroll"):
        w, h = _int(raw.get("w"), 1, MAX_COORD), _int(raw.get("h"), 1, MAX_COORD)
        if w is None or h is None:
            return None
        ev.update(w=w, h=h)
    if k == "click":
        x, y = _int(raw.get("x"), 0, MAX_COORD), _int(raw.get("y"), 0, MAX_COORD)
        tag = _str(raw.get("tag"), _TAG_RE)
        if x is None or y is None or tag is None:
            return None
        ev.update(x=x, y=y, tag=tag)
        if raw.get("priv") is True:
            ev["priv"] = True
        for key, pat in (("ux", _UX_RE), ("role", _ROLE_RE), ("cls", _CLS_RE)):
            val = _str(raw.get(key), pat)
            if val:
                ev[key] = val
        if raw.get("ia") is False:
            ev["ia"] = False          # 押せる部品ではない所
        if raw.get("dead") is True:
            ev["dead"] = True         # 押しても何も起きなかった
        rage = _int(raw.get("rage"), 0, 99)
        if rage:
            ev["rage"] = rage         # 同じ所を短い間に続けて押した回数（3 以上が連打）
        react = _int(raw.get("react"), 0, 60000)
        if react is not None:
            ev["react"] = react       # 押してから画面が変わるまで（ミリ秒）
    elif k == "moves":
        pts = raw.get("pts")
        if not isinstance(pts, list):
            return None
        out = []
        for p in pts:
            if len(out) >= MAX_MOVE_POINTS:
                break
            if isinstance(p, list) and len(p) == 2:
                x, y = _int(p[0], 0, MAX_COORD), _int(p[1], 0, MAX_COORD)
                if x is not None and y is not None:
                    out.append([x, y])
        if not out:
            return None
        ev["pts"] = out
    elif k == "scroll":
        d = raw.get("depth")
        if isinstance(d, bool) or not isinstance(d, (int, float)) or not 0 <= d <= 1:
            return None
        ev["depth"] = round(float(d), 2)
    elif k == "screen":
        frm = _str(raw.get("from"), _SCREEN_RE)
        if frm:
            ev["from"] = frm
    elif k == "error":
        kind = raw.get("kind")
        if kind not in ERROR_KINDS:
            return None
        ev["kind"] = kind
        status = _int(raw.get("status"), 0, 599)
        if status is not None:
            ev["status"] = status
        if raw.get("method") in METHODS:
            ev["method"] = raw["method"]
        path = normalize_api_path(raw.get("path"))
        if path:
            ev["path"] = path
    elif k == "goal":
        name = _str(raw.get("name"), _NAME_RE)
        if name is None:
            return None
        ev["name"] = name
    return ev


def sanitize_batch(obj, now_ms: int) -> tuple[list[dict], int]:
    """送られてきたまとまり {"v":1, "sid":…, "events":[…]} → (保存する件, 捨てた件数)。形が違えば ValueError"""
    if not isinstance(obj, dict) or not isinstance(obj.get("events"), list):
        raise ValueError("形が違います")
    sid = _str(obj.get("sid"), _SID_RE)
    if sid is None:
        raise ValueError("sid の形が違います")
    raw = obj["events"][:MAX_EVENTS_PER_BATCH]
    out = []
    for r in raw:
        ev = sanitize_event(r, sid, now_ms)
        if ev is not None and len(json.dumps(ev, ensure_ascii=False).encode("utf-8")) <= MAX_LINE_BYTES:
            out.append(ev)
    return out, len(obj["events"]) - len(out)


# ---------- 保存 ----------
def _file_for(day: str) -> Path:
    return log_dir() / f"{day}.jsonl"


def _load_day(day: str) -> None:
    """その日の件数と大きさをメモリに（本体の再起動のあとはファイルから数え直す）。_lock の中で呼ぶ"""
    if _mem["day"] == day:
        return
    p = _file_for(day)
    count = size = 0
    if p.exists():
        size = p.stat().st_size
        with p.open("rb") as f:
            count = sum(1 for _ in f)
    _mem.update(day=day, count=count, size=size)


def append(events: list[dict], day: str | None = None) -> dict:
    """今日のファイルに足す。1日の上限を超えた分は捨てる。{"accepted", "full"}"""
    day = day or clock.today_str()
    accepted = 0
    full = False
    with _lock:
        _load_day(day)
        lines = []
        for ev in events:
            line = json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n"
            n = len(line.encode("utf-8"))
            if _mem["count"] + 1 > MAX_EVENTS_PER_DAY or _mem["size"] + n > MAX_FILE_BYTES:
                full = True
                break
            lines.append(line)
            _mem["count"] += 1
            _mem["size"] += n
            accepted += 1
        if lines:
            log_dir().mkdir(parents=True, exist_ok=True)
            with _file_for(day).open("a", encoding="utf-8", newline="\n") as f:
                f.writelines(lines)
        if _mem["count"] >= MAX_EVENTS_PER_DAY:
            full = True
        need_prune = _mem["pruned"] != day
        _mem["pruned"] = day
    if need_prune:
        prune()
    return {"accepted": accepted, "full": full}


def prune(today: str | None = None) -> list[str]:
    """今日を含めて KEEP_DAYS 日分だけ残し、それより前の日のファイルを消す（名前が日付の .jsonl だけを見る）。消した名前の一覧"""
    d = log_dir()
    if not d.is_dir():
        return []
    limit = clock.shift_day(today or clock.today_str(), -(KEEP_DAYS - 1))
    removed = []
    for p in d.iterdir():
        m = _FILE_RE.match(p.name)
        if m and m.group(1) < limit and p.is_file():
            try:
                p.unlink()
                removed.append(p.name)
            except OSError:
                pass
    return removed


def delete_all() -> int:
    """記録を全部消す（本人が設定から）。消したファイルの数"""
    d = log_dir()
    n = 0
    with _lock:
        if d.is_dir():
            for p in d.iterdir():
                if _FILE_RE.match(p.name) and p.is_file():
                    p.unlink()
                    n += 1
        _mem.update(day="", count=0, size=0)
    return n


def read_days(start: str, end: str) -> list[dict]:
    """start〜end（両端を含む）の記録。読めない行は飛ばす"""
    out: list[dict] = []
    d = log_dir()
    if not d.is_dir():
        return out
    for day in clock.iter_days(start, end):
        p = _file_for(day)
        if not p.is_file():
            continue
        with p.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    out.append(ev)
    return out


def period(days: int, end: str | None = None) -> tuple[str, str]:
    """今日まで days 日の (最初の日, 最後の日)"""
    end = end or clock.today_str()
    return (clock.parse_date(end) - timedelta(days=days - 1)).isoformat(), end
