"""今の日時と、日付の共通の道具（本体のどこからでも使う。テストでは now を差し替えられる）。

- 今の日時は必ず clock.now() から取る（datetime.now() / date.today() を各所に書かない）。
  1回の処理の中では now を1回だけ取り、その値を渡していく（0時をまたいで日付と時刻がずれないように）
- 文字列の形：日付 "YYYY-MM-DD"（today_str）、日時 "YYYY-MM-DD HH:MM:SS"（now_str）、時刻 "HH:MM"（hm）
- 制限の判定（時間帯・時刻の計算）と "HH:MM" の形の確認（policy.norm_hm）は policy.py。ここは日付の表記と暦の計算だけ
- UNIX 秒が要るときは clock.timestamp()（time.time() を直接書かない）
"""
import calendar
import re
from datetime import date, datetime, timedelta

WEEKDAY_JA = "月火水木金土日"   # date.weekday() の番号（月=0 … 日=6）で引く


def now() -> datetime:
    """今の日時（PC の時計）。テストはこの関数を差し替える"""
    return datetime.now()


def timestamp() -> float:
    """今の UNIX 秒（clock.now() から作る。time.time() を直接書かない＝テストで now を固定すると一緒に止まる）"""
    return now().timestamp()


def from_timestamp(ts: float) -> datetime:
    """UNIX 秒 → PC の時計の日時（記録の時刻から日付・時刻の文字を作るとき。datetime.fromtimestamp を各所に書かない）"""
    return datetime.fromtimestamp(float(ts))


def today(at: datetime | None = None) -> date:
    return (at or now()).date()


def today_str(at: datetime | None = None) -> str:
    """"YYYY-MM-DD" """
    return today(at).isoformat()


def now_str(at: datetime | None = None) -> str:
    """"YYYY-MM-DD HH:MM:SS"（記録の作成日時などに使う形）"""
    return (at or now()).strftime("%Y-%m-%d %H:%M:%S")


def hm(at: datetime | None = None) -> str:
    """"HH:MM" """
    return (at or now()).strftime("%H:%M")


def parse_date(s) -> date | None:
    """"YYYY-MM-DD" → date。不正・空なら None"""
    try:
        return date.fromisoformat(str(s or "").strip()[:10])
    except ValueError:
        return None


def shift_day(day: str, days: int) -> str:
    """"YYYY-MM-DD" を days 日ずらす"""
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def days_until(due, base: date | None = None) -> int | None:
    """期限 "YYYY-MM-DD" まであと何日か（今日が期限なら 0、過ぎていれば負）。期限なし・不正なら None"""
    d = parse_date(due) if due else None
    if d is None:
        return None
    return (d - (base or today())).days


def month_range(ym: str) -> tuple[date, date]:
    """"YYYY-MM" → (月の初日, 月の末日)。不正なら ValueError"""
    first = datetime.strptime(ym + "-01", "%Y-%m-%d").date()
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    return first, last


def weekday_label(d: date) -> str:
    """"11/8(日)" の形（グラフの横軸用）"""
    return f"{d.month}/{d.day}({WEEKDAY_JA[d.weekday()]})"


def iter_days(start, end) -> list[str]:
    """start〜end（両端を含む。"YYYY-MM-DD" か date）の各日 "YYYY-MM-DD"。end が start より前なら空。
    期間ものの予定を各日に広げるときはこれを使う（同じ while ループを各所に書かない）"""
    d = start if isinstance(start, date) else date.fromisoformat(str(start)[:10])
    last = end if isinstance(end, date) else date.fromisoformat(str(end)[:10])
    out = []
    while d <= last:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def norm_ymd(s, default) -> str:
    """'2026-1-5…' → '2026-01-05'（外から来た日付の形をそろえる。先頭の年月日だけ見る）。読めなければ default"""
    m = re.match(r"^(20\d{2})-(\d{1,2})-(\d{1,2})", str(s or "").strip())
    if not m:
        return default
    return f"{int(m.group(1))}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
