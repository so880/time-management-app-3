"""小窓（quick_widget）の計測を、本体が自分の時計で確かめるための記録（2026-11-06）。

小窓は計測中に20秒ごとに ping を送ってくる。本体は「ping が続いていた区間」を自分の時計で記録しておき、
小窓から届いた勉強の記録（POST /api/logs）は、その区間の長さまでしか受け付けない。
→ curl などで「600分やった」と1回送るだけで勉強目標・習慣を満たす抜け道を防ぐ
  （偽装するには、実際の時間ずっと ping を送り続ける必要がある）。

- 区間：ping が GAP_SEC 以上途切れたら別の区間にする
- 小窓の再起動（restart_all など）で途切れても、CHAIN_GAP_SEC 以内なら同じ計測の続きとして合計する
  （値は policy.WIDGET_RESUME_LIMIT_SEC。小窓の widget/state.RESUME_LIMIT_SEC も同じ値を読む）
- 小窓が知らせた「始めた時刻」（started_at）を区間に "sa" として残し、同じ始めた時刻の区間は、途切れが長くても
  同じ計測として合計する（2026-11-08：本体が約80分応答しなかった間も小窓は計測を続けていたのに、
  途切れが CHAIN_GAP_SEC を超えたため、その前に確かめた96分が記録から外れていた）。
  数えるのは本体が確かめた区間の長さだけ（途切れの間は数えない）なので、確かめた時間を超えては記録できない
- 計測の最初の区間だけ、開始の知らせが届くまでの遅れ（START_LATENCY_SEC 以内）を小窓の始めた時刻から数える
  （スマホから始めた計測で、届くまでの約1秒のために12分が11分になっていた）
- 記録してよい分数＝確かめられた秒数（最初の ping から最後の ping まで）の切り捨て。余裕の秒数は足さない。
  ping の間隔（PING_SEC）より短い区間は 0 秒
- 一度使った区間は「使用済み」にして、同じ時間を二度記録させない
- 本体の再起動で消えないよう settings["widget_sessions"] に保存する（ping・知らせを受け取るたび・使用時。
  以前は60秒ごとで、本体の再起動の直前の最大60秒が消えていた）。
  ここでは commit しない：ping の API・記録の API（POST /api/logs）の最後の commit で、記録と一緒に保存される
  （「使用済み」と記録の追加が同じトランザクション）

メモリの状態（本体は1つのプロセスで動く前提。main.py の説明）：
- _cache は commit された内容だけを持つ。変更はそのセッションの作業用の写し（db.info）に書き、
  commit の後で _cache に反映する（取り消されたら写しを捨てるだけ）
- 記録の API が同時に2本来ても同じ区間を二度使わないよう、使用中の区間は commit まで _reserved で押さえる
"""
import copy
import threading

from sqlalchemy import event
from sqlalchemy.orm import Session

from . import clock, crud, policy

SETTING_KEY = "widget_sessions"
GAP_SEC = 60            # ping（20秒ごと）がこれ以上途切れたら別の区間
CHAIN_GAP_SEC = policy.WIDGET_RESUME_LIMIT_SEC   # 小窓の再起動による途切れはこれ以内なら続き
GRACE_SEC = 120         # どの区間の記録かを見分けるときの時刻の許容差だけに使う（分数には足さない）
PING_SEC = 20           # 小窓の ping の間隔（widget/backend.PING_MS）。これより短い区間は確かめられた時間とみなさない
# 開始・終了の知らせ（POST /api/widget/state）が本体に届くまでの時間の差の許容（同じ PC の中なので数ミリ秒）。
# ちょうど25分で止めた計測が、届く時間の差で 24分59.99秒 と数えられて24分にならないようにするためだけに足す
NET_TOLERANCE_SEC = 0.5
KEEP = 200              # 保存しておく区間の数（長い計測が何度も途切れても、計測の途中の区間が押し出されないように）
START_LATENCY_SEC = 5   # 開始の知らせが届くまでの遅れの許容（計測の最初の区間だけ。それより前は数えない）
SA_MATCH_SEC = 2        # 「同じ始めた時刻」とみなす差（小窓が送る started_at は小数の秒で毎回同じ値）
RESERVE_TTL_SEC = 120   # 使用中の押さえの有効期限（commit も取り消しも来なかったときの保険）

_lock = threading.Lock()
_cache: dict = {"loaded": False, "sessions": [], "saved_at": 0.0}
_reserved: dict[float, float] = {}   # 使用中（commit 待ち）の区間の start → 押さえた時刻
_STAGE = "widget_sessions_stage"     # db.info に置く作業用の写し {"sessions": [...], "saved_at": float}


def _load_locked(db: Session) -> None:
    if not _cache["loaded"]:
        raw = crud.get_setting(db, SETTING_KEY) or []
        _cache["sessions"] = [s for s in raw if isinstance(s, dict) and "start" in s and "last" in s] \
            if isinstance(raw, list) else []
        _cache["loaded"] = True


def _merge_locked(staged: list[dict]) -> None:
    """commit された写しを _cache に反映する（同じ区間は start で突き合わせ、新しい方の値を残す）"""
    by_start = {float(s["start"]): s for s in _cache["sessions"]}
    for s in staged:
        cur = by_start.get(float(s["start"]))
        if cur is None:
            by_start[float(s["start"])] = dict(s)
        else:
            cur["last"] = max(float(cur["last"]), float(s["last"]))
            cur["task"] = s.get("task", cur.get("task"))
            cur["used"] = bool(cur.get("used") or s.get("used"))
            if s.get("sa") is not None:
                cur["sa"] = s["sa"]
    _cache["sessions"] = sorted(by_start.values(), key=lambda x: float(x["start"]))[-KEEP:]


def _after_commit(session: Session) -> None:
    stage = session.info.pop(_STAGE, None)
    if stage is None:
        return
    with _lock:
        _merge_locked(stage["sessions"])
        _cache["saved_at"] = max(_cache["saved_at"], stage["saved_at"])
        for start in stage.get("reserved", ()):
            _reserved.pop(start, None)


def _after_rollback(session: Session) -> None:
    stage = session.info.pop(_STAGE, None)
    if stage is None:
        return
    with _lock:
        for start in stage.get("reserved", ()):
            _reserved.pop(start, None)


def _stage_locked(db: Session) -> dict:
    """このセッションの作業用の写し（無ければ _cache から作り、commit・取り消しのときの処理を登録する）"""
    stage = db.info.get(_STAGE)
    if stage is None:
        _load_locked(db)
        stage = {"sessions": copy.deepcopy(_cache["sessions"]), "saved_at": _cache["saved_at"], "reserved": []}
        db.info[_STAGE] = stage
        db.connection()   # トランザクションを始めておく（commit で after_commit が必ず呼ばれるように）
        if not event.contains(db, "after_commit", _after_commit):
            event.listen(db, "after_commit", _after_commit)
            event.listen(db, "after_rollback", _after_rollback)
    return stage


def _save(db: Session, stage: dict, now: float) -> None:
    """保存する（commit は呼び出し側の API）"""
    crud.set_setting(db, SETTING_KEY, stage["sessions"][-KEEP:])
    stage["saved_at"] = now


def reset_cache() -> None:
    """メモリの記録を捨てる（次に DB から読み直す）。テストで使う"""
    with _lock:
        _cache.update({"loaded": False, "sessions": [], "saved_at": 0.0})
        _reserved.clear()


def _same_start(a, b) -> bool:
    """2つの区間が、小窓の同じ計測（同じ始めた時刻）のものか"""
    sa, sb = a.get("sa"), b.get("sa")
    return sa is not None and sb is not None and abs(float(sa) - float(sb)) <= SA_MATCH_SEC


def observe(db: Session, task: str, now: float | None = None, started_at: float | None = None) -> None:
    """計測中の ping を受け取ったときに呼ぶ。今の区間を延ばすか、新しい区間を始める。
    started_at は小窓が知らせた計測の始めた時刻（同じ計測の区間を見分けるため。時間の長さには使わない。
    計測の最初の区間だけ、START_LATENCY_SEC 以内の届く遅れを始めた時刻から数える）。
    受け取るたびに保存する（commit は呼び出し側。本体を再起動しても確かめた時間を失わない）"""
    now = clock.timestamp() if now is None else now
    sa = float(started_at) if started_at is not None and started_at <= now + 5 else None
    with _lock:
        stage = _stage_locked(db)
        sessions = stage["sessions"]
        last = sessions[-1] if sessions else None
        if last and not last.get("used") and 0 <= now - float(last["last"]) <= GAP_SEC:
            last["last"] = now
            last["task"] = task
            if sa is not None and last.get("sa") is None:
                last["sa"] = sa
            _save(db, stage, now)
            return
        seg = {"start": now, "last": now, "task": task, "used": False}
        if sa is not None:
            seg["sa"] = sa
            first = not any(not s.get("used") and _same_start(s, seg) for s in sessions)
            if first and 0 <= now - sa <= START_LATENCY_SEC:
                seg["start"] = sa   # 開始の知らせが届くまでの遅れ（数秒）だけ。区間の重なりは作らない
                if last is not None and float(last["last"]) > sa:
                    seg["start"] = now
        sessions.append(seg)
        del sessions[:-KEEP]
        _save(db, stage, now)


def observe_stop(db: Session, now: float | None = None) -> bool:
    """小窓が計測を止めた知らせ（本体の時計で受け取った時刻）。今の区間の終わりを止めた時刻まで延ばす
    （最後の ping から止めるまでの時間も、本体が確かめた時間に入れる）。新しい区間は作らない。
    延ばしたら True（最後の ping から GAP_SEC より後の知らせ・使用済みの区間は延ばさない）"""
    now = clock.timestamp() if now is None else now
    with _lock:
        stage = _stage_locked(db)
        sessions = stage["sessions"]
        last = sessions[-1] if sessions else None
        if not last or last.get("used") or not 0 <= now - float(last["last"]) <= GAP_SEC:
            return False
        last["last"] = now
        _save(db, stage, now)
        return True


def _reserved_now(now_wall: float) -> set[float]:
    for k in [k for k, at in _reserved.items() if now_wall - at > RESERVE_TTL_SEC]:
        _reserved.pop(k, None)
    return set(_reserved)


def _chain(sessions: list[dict], end_ts: float, skip: set[float] = frozenset()) -> list[int]:
    """end_ts に終わった計測にあたる区間（未使用）の番号。直前の区間から、途切れが短いものをさかのぼる"""
    def unusable(s):
        return s.get("used") or float(s["start"]) in skip
    idx = None
    for i in range(len(sessions) - 1, -1, -1):
        s = sessions[i]
        if unusable(s):
            continue
        if float(s["start"]) <= end_ts + GRACE_SEC and float(s["last"]) >= end_ts - GRACE_SEC:
            idx = i
            break
    if idx is None:
        return []
    out = [idx]
    for i in range(idx - 1, -1, -1):
        s, nxt = sessions[i], sessions[out[-1]]
        if unusable(s):
            break
        # 途切れが短い（小窓の再起動など）か、小窓が同じ始めた時刻を知らせていた（本体が応答しなかった間も
        # 小窓は同じ計測を続けていた）なら同じ計測の続き。途切れの間の時間は数えない（_verified_seconds）
        if float(nxt["start"]) - float(s["last"]) > CHAIN_GAP_SEC and not _same_start(s, nxt):
            break
        out.append(i)
    return out


def _verified_seconds(sessions: list[dict], ids: list[int]) -> float:
    """区間の長さ（最初の ping から最後の ping まで、本体の時計）の合計。
    ping の間隔より短い区間（ping 1〜2回だけ）は 0 秒として数える（ping と記録を繰り返して分数を稼げない）"""
    total = 0.0
    for i in ids:
        length = float(sessions[i]["last"]) - float(sessions[i]["start"])
        if length >= PING_SEC:
            total += length
    return total


def _sessions_locked(db: Session) -> list[dict]:
    """読むだけの区間：この db の作業用の写し（まだ commit していない変更）があればそれ、無ければキャッシュ（_lock の中で呼ぶ）"""
    stage = db.info.get(_STAGE)
    if stage is None:
        _load_locked(db)
        return _cache["sessions"]
    return stage["sessions"]


def observed_seconds(db: Session, now: float | None = None) -> int:
    """いま計測中の計測について、本体が確かめられた秒数（使用済みにはしない）"""
    now = clock.timestamp() if now is None else now
    with _lock:
        sessions = _sessions_locked(db)
        return int(_verified_seconds(sessions, _chain(sessions, now)))


def observed_intervals(db: Session, now: float | None = None) -> list[tuple[float, float]]:
    """いま計測中の計測について、本体が確かめた区間 [(始め, 終わり)]（使用済みにはしない。claim が返す区間と同じ選び方）。
    計測中の「いま止めたら数える分」の表示（services/counting.live_view）に使う"""
    now = clock.timestamp() if now is None else now
    with _lock:
        sessions = _sessions_locked(db)
        return sorted((float(sessions[i]["start"]), float(sessions[i]["last"])) for i in _chain(sessions, now)
                      if float(sessions[i]["last"]) - float(sessions[i]["start"]) >= PING_SEC)


def last_seen(db: Session) -> float:
    """手のタイマー（小窓）の区間の最後の時刻（本体の時計。区間が無ければ 0）。
    自動のタイマー（services/autotimer）は、これより後からしか自動の区間を始めない（同じ時間を二重に数えないため）"""
    with _lock:
        return max((float(s["last"]) for s in _sessions_locked(db)), default=0.0)


def claim(db: Session, end_ts: float) -> tuple[int, list[tuple[float, float]]]:
    """end_ts に終わった計測について、記録してよい分数と、確かめた区間 [(始め, 終わり)]（本体の時計の UNIX 秒）を返し、
    その区間を使用済みにする（commit は呼び出し側。記録の追加と同じ commit にする。commit までは他の要求から使えないよう押さえる）。
    区間は在席の確かめに使う（この区間のうちカメラで席にいた分だけを数える。services/presence）"""
    with _lock:
        stage = _stage_locked(db)
        sessions = stage["sessions"]
        now_wall = clock.timestamp()
        ids = _chain(sessions, end_ts, _reserved_now(now_wall) - set(stage["reserved"]))
        if not ids:
            return 0, []
        sec = _verified_seconds(sessions, ids)
        intervals = sorted((float(sessions[i]["start"]), float(sessions[i]["last"])) for i in ids
                           if float(sessions[i]["last"]) - float(sessions[i]["start"]) >= PING_SEC)
        if sec > 0:
            sec += NET_TOLERANCE_SEC   # 知らせが届くまでの時間の差だけ（確かめた区間がある計測にだけ）
        for i in ids:
            sessions[i]["used"] = True
            start = float(sessions[i]["start"])
            _reserved[start] = now_wall
            stage["reserved"].append(start)
        _save(db, stage, now_wall)
        return int(sec // 60), intervals   # 確かめられた秒数の切り捨て（足すのは届く時間の差 NET_TOLERANCE_SEC だけ）


def all_intervals(db: Session) -> list[tuple[float, float]]:
    """覚えている小窓の手のタイマーの区間すべて [(始め, 終わり)]（使用済みも。読むだけ）。
    iPhone のタイマーの記録が PC の計測と重なった分を数えないのに使う（services/pc_timers）"""
    with _lock:
        return [(float(x["start"]), float(x["last"])) for x in _sessions_locked(db)]
