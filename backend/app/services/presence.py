"""📷 在席の確かめ（2026-11-10 依頼者の決定）：タイマーの分のうち「カメラで席にいた分」だけを数える。

決まり（定数と1分の判定は policy.py の PRESENCE_* ／ presence_minute_state ／ presence_credited_flags）
- 習慣の完了・ゲームの勉強目標に数える分 ＝ 本体が確かめたタイマーの区間 ∩ 席にいたと判定した分
  （画角外・カメラ停止・記録だけの習慣の完了は、これまでどおりタイマーだけで数える：habit_options.timer_only）
- webcam_worker が約2秒ごとに撮って判定し、まとめて送ってくる（POST /api/presence/ping。ワーカーの合言葉つき）。
  ここで1分ごとに数え、presence_minutes（DB）に書く。画像はここには来ない
- 1分の判定：サンプル15未満＝N（カメラが使えない）、半分以上が暗い＝D、顔のあったサンプルが半分以上＝P、それ以外＝A。
  X＝勉強ではない（スマホ・深くもたれた姿勢）と本番で判定した分（services/activity が書く。いつでも数えない）
- タイマーの区間の中の、前後を P に挟まれた2分以下の A は数える。D・N・写真の疑いは数えない
- 写真の疑い：5分の区切りで、顔の中心がほとんど動かず、その間キーボード・マウスの操作も無い → その5分の P を数えない
- 在席判定をオフにした日は、タイマーの分をそのまま数える（オフにするのは制限中は不可・翌日から：presence_api）
- 授業・面接の前後・特例・カメラ停止の習慣の時間帯はカメラを開かないので N になり、数えない（制限はその間外れている）

設定（settings。key/JSON）
  presence_enabled    … true / false、または {"value", "since", "prev"}（オフにする変更は since＝翌日から有効）
  presence_thresholds … {"score": {"value", "since", "prev"}, "dark": {...}}（甘くする変更は翌日から有効）
  presence_calibration … 最後の調整の結果（サンプルごとの確からしさ・明るさだけ。画像は持たない）
  presence_enforce    … 試運転→本番（2026-11-10 依頼者の決定：調整を終えた翌日から数え方に使う）
                         {"from": 本番になる日, "stop_from": 試運転に戻る日 or "", "calibrated_at": 調整を終えた日時}
                         from より前は試運転（カメラで判定・表示するだけで、数え方はタイマーの分のまま）。
                         調整を終えると from＝翌日（すでに本番ならそのまま）。試運転に戻すのは制限中は不可・翌日から

メモリ（本体は1つのプロセスで動く前提。_lock で守る）
  今の数分の明るさ（中央値を出すため）・顔の中心と操作の無かった秒数（写真の疑いの判定）・最後のサンプル・
  ワーカーが最後に設定を読んだときの「監視中か」。本体を再起動すると消える（DB の分ごとの結果は残る）
"""
import statistics
import threading
from collections import deque
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock, crud, models, policy

KEY_ENABLED = "presence_enabled"
KEY_THRESHOLDS = "presence_thresholds"
KEY_CALIBRATION = "presence_calibration"
KEY_ENFORCE = "presence_enforce"
SETTING_KEYS = (KEY_ENABLED, KEY_THRESHOLDS, KEY_CALIBRATION, KEY_ENFORCE)

MAX_SAMPLE_AGE_SEC = 60        # これより古いサンプル（送り直しの遅れ）は受け付けない
MAX_SAMPLES_PER_MIN = 60 // policy.PRESENCE_SAMPLE_SEC + 5   # 1分に数えるサンプルの上限（重複・水増しを数えない）
KEEP_SEC = 15 * 60             # 顔の中心・操作の記録をメモリに残す長さ
WORKER_STALE_SEC = 30          # 最後のサンプルからこれ以上たったら「カメラが使えない」とみなす（表示用）
MONITOR_STALE_SEC = 75         # ワーカーが設定を読みに来なくなってこれ以上たったら「ワーカーが止まっている」

_lock = threading.Lock()
_bright: dict[tuple[str, str], list[float]] = {}   # (日付, 分) → その分の明るさ
_seen: dict[tuple[str, str], set] = {}             # (日付, 分) → 受け付けたサンプルの時刻（重複を数えない）
_faces: deque = deque()     # (時刻, x, y)：顔の中心（判定用の幅 PRESENCE_DETECT_WIDTH の画像の上の px）
_idle: deque = deque()      # (時刻, 操作の無かった秒数 or None)
_live_done: set = set()     # 判定し終えた5分の区切り（日付, 区切りの最初の分）
_last: dict = {"ts": 0.0, "brightness": None, "score": None, "faces": 0, "detector": "", "state": ""}
_monitor: dict = {"at": 0.0, "state": None}


def reset_memory() -> None:
    """メモリの記録を捨てる（テスト用）"""
    with _lock:
        _bright.clear()
        _seen.clear()
        _faces.clear()
        _idle.clear()
        _live_done.clear()
        _last.update({"ts": 0.0, "brightness": None, "score": None, "faces": 0, "detector": "", "state": ""})
        _monitor.update({"at": 0.0, "state": None})


# ---------- 設定（甘くする変更は翌日から） ----------
def effective_value(raw, default, day: str) -> tuple:
    """{"value", "since", "prev"} か、そのままの値 → (今日の有効値, 翌日からの値 or None, since)。
    since の前の日は prev（甘くする変更は翌日から）。services/activity の設定も同じ形でここを読む"""
    if isinstance(raw, dict) and "value" in raw:
        since = str(raw.get("since") or "")
        if since and day < since:
            return raw.get("prev", default), raw.get("value"), since
        return raw.get("value", default), None, ""
    return (default if raw is None else raw), None, ""


def enabled_on(settings: dict, day: str | None = None) -> bool:
    """その日に在席判定（＝在席の確かめ）が有効か"""
    eff, _p, _s = effective_value(settings.get(KEY_ENABLED), False, day or clock.today_str())
    return bool(eff)


def enabled_info(settings: dict, day: str | None = None) -> dict:
    eff, pend, since = effective_value(settings.get(KEY_ENABLED), False, day or clock.today_str())
    return {"enabled": bool(eff), "enabled_pending": (None if pend is None else bool(pend)), "enabled_since": since}


def enabled_change(settings: dict, value: bool, today: str | None = None) -> tuple[object, bool]:
    """presence_enabled に書く値と、それが「甘くする変更」（オン→オフ）か。オンにするのはすぐ、オフは翌日から"""
    today = today or clock.today_str()
    cur = enabled_on(settings, today)
    if value:
        return True, False
    if not cur:
        return False, False
    return {"value": False, "since": clock.shift_day(today, 1), "prev": True}, True


# ---------- 試運転→本番（調整を終えた翌日から数え方に使う） ----------
def _enforce_raw(settings: dict) -> dict:
    raw = settings.get(KEY_ENFORCE)
    return raw if isinstance(raw, dict) else {}


def enforced_on(settings: dict, day: str | None = None) -> bool:
    """その日が本番か（from 以後で、試運転に戻る日 stop_from より前）。調整がまだなら試運転"""
    day = day or clock.today_str()
    raw = _enforce_raw(settings)
    start, stop = str(raw.get("from") or ""), str(raw.get("stop_from") or "")
    return bool(start) and day >= start and not (stop and day >= stop)


def gating_on(settings: dict, day: str | None = None) -> bool:
    """その日、席にいた分だけを数えるか（在席判定がオン かつ 本番）。試運転・オフの日はタイマーの分のまま"""
    day = day or clock.today_str()
    return enabled_on(settings, day) and enforced_on(settings, day)


def _md(day: str) -> str:
    d = clock.parse_date(day)
    return f"{d.month}月{d.day}日" if d else day


def mode_info(settings: dict, day: str | None = None) -> dict:
    """数え方の段階 {"mode": off/trial/on, "mode_label", "enforce_from", "enforce_stop_from", "calibrated_at"}。
    試運転のときは "trial_until"（本番になる日。決まっていなければ空）も"""
    day = day or clock.today_str()
    raw = _enforce_raw(settings)
    start, stop = str(raw.get("from") or ""), str(raw.get("stop_from") or "")
    out = {"enforce_from": start, "enforce_stop_from": stop, "calibrated_at": str(raw.get("calibrated_at") or "")}
    if not enabled_on(settings, day):
        return {**out, "mode": "off", "mode_label": "在席判定はオフ（タイマーの時間をそのまま数えます）"}
    if enforced_on(settings, day):
        label = "本番：タイマーの時間のうち、席にいた分だけを数えています"
        if stop:
            label += f"（{_md(stop)}から試運転に戻ります）"
        return {**out, "mode": "on", "mode_label": label}
    if start and day < start and not (stop and stop <= start):
        return {**out, "mode": "trial", "trial_until": start,
                "mode_label": f"試運転中（{_md(start)}から数え方に使います）：いまはタイマーの時間をそのまま数えます"}
    return {**out, "mode": "trial", "trial_until": "",
            "mode_label": "試運転中（調整を終えた翌日から数え方に使います）：いまはタイマーの時間をそのまま数えます"}


def enforce_after_calibration(settings: dict, today: str | None = None, at: str = "") -> dict:
    """調整を終えたときに presence_enforce に書く値。本番になる日＝翌日。
    すでに本番の日はそのまま（効き始めを遅らせない）。試運転に戻す予定は取り消す（厳しくする側なのですぐ）"""
    today = today or clock.today_str()
    raw = _enforce_raw(settings)
    tomorrow = clock.shift_day(today, 1)
    start = str(raw.get("from") or "")
    if enforced_on(settings, today):
        new_from = start
    elif start and today < start <= tomorrow and not raw.get("stop_from"):
        new_from = start
    else:
        new_from = tomorrow
    return {"from": new_from, "stop_from": "", "calibrated_at": at or clock.now_str()}


def enforce_stop_change(settings: dict, today: str | None = None) -> tuple[dict | None, bool]:
    """試運転に戻す（本番の取りやめ・本番になる予定の取り消し）ときに書く値と、それが「弱める変更」か。
    戻るのは翌日から（stop_from＝明日）。書くことが無ければ (None, False)"""
    today = today or clock.today_str()
    raw = _enforce_raw(settings)
    tomorrow = clock.shift_day(today, 1)
    start, stop = str(raw.get("from") or ""), str(raw.get("stop_from") or "")
    if not start or (stop and stop <= tomorrow):
        return None, False
    return {**raw, "stop_from": tomorrow}, True


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def thresholds(settings: dict, day: str | None = None) -> dict:
    """今日の基準 {"score", "dark", "score_pending", "dark_pending", "since"}"""
    day = day or clock.today_str()
    raw = settings.get(KEY_THRESHOLDS) or {}
    raw = raw if isinstance(raw, dict) else {}
    out = {"since": ""}
    for key, default, rng in (("score", policy.PRESENCE_SCORE_THRESHOLD, policy.PRESENCE_SCORE_RANGE),
                              ("dark", policy.PRESENCE_DARK_BRIGHTNESS, policy.PRESENCE_DARK_RANGE)):
        eff, pend, since = effective_value(raw.get(key), default, day)
        try:
            out[key] = _clamp(float(eff), *rng)
        except (TypeError, ValueError):
            out[key] = float(default)
        out[f"{key}_pending"] = None if pend is None else float(pend)
        if since:
            out["since"] = since
    return out


def thresholds_change(settings: dict, score: float | None, dark: float | None,
                      today: str | None = None) -> tuple[dict, bool]:
    """presence_thresholds に書く値と、甘くする変更（基準を下げる）を含むか。
    上げる変更はすぐ、下げる変更は翌日から（since＝明日、prev＝今の有効値）"""
    today = today or clock.today_str()
    cur = thresholds(settings, today)
    raw = settings.get(KEY_THRESHOLDS) or {}
    new = dict(raw) if isinstance(raw, dict) else {}
    looser = False
    for key, val, rng in (("score", score, policy.PRESENCE_SCORE_RANGE), ("dark", dark, policy.PRESENCE_DARK_RANGE)):
        if val is None:
            continue
        val = round(_clamp(float(val), *rng), 3)
        if val < cur[key]:
            looser = True
            new[key] = {"value": val, "since": clock.shift_day(today, 1), "prev": cur[key]}
        else:
            new[key] = {"value": val, "since": "", "prev": val}
    return new, looser


# ---------- サンプルを受け取る ----------
# この PC の時刻（日本時間）での UNIX 秒 0 の日時。Windows の fromtimestamp は 1970 年付近・負の値で失敗するため、
# 一度だけ求めて足し算で日時にする（日本時間は夏時間が無く、ずれは一定）
_LOCAL_EPOCH = datetime.fromtimestamp(2 * 86400) - timedelta(days=2)


def _local(ts: float) -> datetime:
    return _LOCAL_EPOCH + timedelta(seconds=float(ts))


def _minute_key(ts: float) -> tuple[str, str]:
    d = _local(ts)
    return d.date().isoformat(), d.strftime("%H:%M")


def note_monitor(state: dict) -> None:
    """ワーカーが設定を読みに来たときの「いま監視すべきか」（presence_api.monitor_state）を覚える（表示用）"""
    with _lock:
        _monitor.update({"at": clock.timestamp(), "state": dict(state)})


NO_CAMERA_REASONS = ("camera_off", "exempt", "class")   # カメラを開いてはいけない理由（presence_api も読む。映り方の確認・調整も断る）


def camera_allowed(now_ts: float | None = None) -> bool:
    """ワーカーが最後に設定を読んだとき、カメラを使ってよい時間だったか（授業・面接の前後・特例・時間外は False）。
    ワーカーが読みに来ていない（止まっている）ときも False（そのときはサンプルも届かない）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        mon = dict(_monitor)
    st = mon["state"]
    if st is None or now_ts - mon["at"] > MONITOR_STALE_SEC:
        return False
    return bool(st.get("camera_ok")) and st.get("reason") not in NO_CAMERA_REASONS


def record_samples(db: Session, samples: list[dict], now_ts: float | None = None) -> dict:
    """ワーカーのサンプル [{ts, score, faces, brightness, cx, cy, idle_sec, detector}] を1分ごとに数える。
    受け付けるのは MAX_SAMPLE_AGE_SEC 以内・未来でないもの・同じ時刻の2回目でないもの。commit は呼び出し側。
    戻り値 {"accepted": 数, "minutes": [書いた分]}"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    settings = crud.get_all_settings(db)
    th = thresholds(settings)
    touched: dict[tuple[str, str], models.PresenceMinute] = {}
    accepted = 0
    with _lock:
        for s in sorted(samples, key=lambda x: float(x.get("ts") or 0)):
            try:
                ts = float(s.get("ts"))
            except (TypeError, ValueError):
                continue
            if not (now_ts - MAX_SAMPLE_AGE_SEC <= ts <= now_ts + 2):
                continue
            key = _minute_key(ts)
            seen = _seen.setdefault(key, set())
            stamp = round(ts, 1)
            if stamp in seen or len(seen) >= MAX_SAMPLES_PER_MIN:
                continue
            seen.add(stamp)
            row = touched.get(key) or db.get(models.PresenceMinute, key)
            if row is None:
                row = models.PresenceMinute(date=key[0], minute=key[1], state="N", samples=0, detected=0, dark=0,
                                            liveness_ok=True)
                db.add(row)
            touched[key] = row
            bright = s.get("brightness")
            bright = float(bright) if isinstance(bright, (int, float)) else None
            score = float(s.get("score") or 0.0)
            dark = bright is not None and bright < th["dark"]
            det = (not dark) and score >= th["score"]
            row.samples = int(row.samples or 0) + 1
            row.detected = int(row.detected or 0) + (1 if det else 0)
            row.dark = int(row.dark or 0) + (1 if dark else 0)
            if bright is not None:
                buf = _bright.setdefault(key, [])
                buf.append(bright)
                row.brightness_median = round(statistics.median(buf), 1)
            # X（勉強ではないと本番で判定した分：services/activity）はサンプルが後から届いても戻さない
            row.state = "X" if row.state == "X" else policy.presence_minute_state(row.samples, row.detected, row.dark)
            cx, cy = s.get("cx"), s.get("cy")
            if det and isinstance(cx, (int, float)) and isinstance(cy, (int, float)):
                _faces.append((ts, float(cx), float(cy)))
            idle = s.get("idle_sec")
            _idle.append((ts, float(idle) if isinstance(idle, (int, float)) else None))
            _last.update({"ts": ts, "brightness": bright, "score": score, "faces": int(s.get("faces") or 0),
                          "detector": str(s.get("detector") or ""), "state": "dark" if dark else
                          ("face" if det else "no_face")})
            accepted += 1
        _forget_old_locked(now_ts)
    db.flush()
    evaluate_liveness(db, now_ts)
    return {"accepted": accepted, "minutes": sorted(f"{d} {m}" for d, m in touched)}


def _forget_old_locked(now_ts: float) -> None:
    limit = now_ts - KEEP_SEC
    while _faces and _faces[0][0] < limit:
        _faces.popleft()
    while _idle and _idle[0][0] < limit:
        _idle.popleft()
    old = _minute_key(now_ts - 5 * 60)
    for d in (_bright, _seen):
        for k in [k for k in d if k < old]:
            d.pop(k, None)
    lim_key = _minute_key(limit)
    for k in [k for k in _live_done if k < lim_key]:
        _live_done.discard(k)


# ---------- 写真の疑い（5分の区切り） ----------
def _window_start(ts: float) -> float:
    """その時刻を含む5分の区切りの始め（UNIX 秒。日本時間は UTC から5分の端数がずれないので切り捨てでよい）"""
    span = policy.LIVENESS_WINDOW_MIN * 60
    return (float(ts) // span) * span


def evaluate_liveness(db: Session, now_ts: float | None = None, include_partial: bool = False) -> list[str]:
    """5分の区切りごとに写真の疑いを判定し、その区切りの分の liveness_ok を書く。
    終わった区切りは1回だけ（結果を確定）。include_partial なら、いま途中の区切りも今ある材料で判定する
    （タイマーを止めた時点で数える分を決めるため。疑いがあれば数えない側）。戻り値＝疑いのあった区切りの最初の分"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    cur_start = _window_start(now_ts)
    with _lock:
        faces = list(_faces)
        idles = list(_idle)
        done = set(_live_done)
    starts = sorted({_window_start(t) for t, *_ in faces} | {_window_start(t) for t, _ in idles})
    flagged = []
    for w0 in starts:
        complete = w0 < cur_start
        key = _minute_key(w0)
        if (complete and key in done) or (not complete and not include_partial):
            continue
        # 区切りの始めが KEEP_SEC より前：顔の位置・操作の記録の前の方がメモリから消えている。残った後ろの方だけで
        # 判定し直すと、終わったときの判定（区切り全体の材料）と違う結果になる（2026-11-25、席にいたのに写真の疑いに
        # 変わり、自動のタイマーが「席を離れた」で止まった）。終わった区切りの判定はそのまま残す
        if w0 < now_ts - KEEP_SEC:
            continue
        w1 = w0 + policy.LIVENESS_WINDOW_MIN * 60
        centers = [(x, y) for t, x, y in faces if w0 <= t < w1]
        win_idle = [(t, i) for t, i in idles if w0 <= t < w1]
        if win_idle:
            t_last, idle_last = max(win_idle, key=lambda x: x[0])
            # 区切りの最初から最後のサンプルまで、操作が1回も無かったか（読めない値は「無かった」側）
            no_input = idle_last is None or idle_last >= (t_last - w0) - policy.PRESENCE_SAMPLE_SEC
        else:
            no_input = True
        bad = policy.liveness_suspicious(centers, no_input)
        if bad or complete:
            for i in range(policy.LIVENESS_WINDOW_MIN):
                row = db.get(models.PresenceMinute, _minute_key(w0 + 60 * i))
                if row is not None:
                    row.liveness_ok = not bad
        if bad:
            flagged.append(f"{key[0]} {key[1]}")
        if complete:
            with _lock:
                _live_done.add(key)
    db.flush()
    return flagged


# ---------- 数える分 ----------
def day_rows(db: Session, day: str) -> dict[str, models.PresenceMinute]:
    """その日の分ごとの結果 {"HH:MM": 行}"""
    return {r.minute: r for r in db.execute(
        select(models.PresenceMinute).where(models.PresenceMinute.date == day)).scalars().all()}


def _buckets(intervals: list[tuple[float, float]]) -> list[tuple[str, str, float]]:
    """区間の集まり → [(日付, 分, その分と重なる秒)]（重なる区間は1回だけ数える。古い順）"""
    acc: dict[tuple[str, str], float] = {}
    order = []
    merged = []
    for a, b in sorted((float(a), float(b)) for a, b in intervals if b > a):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for a, b in merged:
        t = (a // 60) * 60   # 分の始め（日本時間は UTC から分の端数がずれないので、UNIX 秒のまま切り捨てでよい）
        while t < b:
            key = _minute_key(t)
            ov = min(b, t + 60) - max(a, t)
            if ov > 0:
                if key not in acc:
                    order.append(key)
                    acc[key] = 0.0
                acc[key] += ov
            t += 60
    return [(d, m, acc[(d, m)]) for d, m in order]


def minute_detail(db: Session, intervals: list[tuple[float, float]],
                  settings: dict | None = None) -> list[tuple[str, str, float, str, bool]]:
    """タイマーの区間の集まりを1分ずつに分けた [(日付, "HH:MM", その分と重なる秒, 状態, 数えるか)]（古い順）。
    状態は P/A/D/N/X と L（写真の疑いの P）。数えるかは credited_seconds と同じ決まり（在席判定がオフの日・試運転の日は
    X 以外を数える）。数える前に、いま途中の5分の区切りの写真の疑いも判定する。
    数える分（credited_seconds）と、数えなかった分の理由の内訳（services/counting）はどちらもこれを使う"""
    settings = crud.get_all_settings(db) if settings is None else settings
    evaluate_liveness(db, include_partial=True)
    buckets = _buckets(intervals)
    rows: dict[str, dict] = {}
    for d in {b[0] for b in buckets}:
        rows[d] = day_rows(db, d)
    states, live = [], []
    for d, m, _ov in buckets:
        r = rows[d].get(m)
        states.append(r.state if r is not None else "N")
        live.append(True if r is None else bool(r.liveness_ok))
    flags = policy.presence_credited_flags(states, live)
    gated_by_day: dict[str, bool] = {}
    out = []
    for (d, m, ov), st, ok, lv in zip(buckets, states, flags, live):
        if d not in gated_by_day:
            gated_by_day[d] = gating_on(settings, d)
        # X（勉強ではない：本番の判定）の分は、在席判定がオフ・試運転の日でも数えない
        counted = st != "X" and (ok or not gated_by_day[d])
        out.append((d, m, ov, "L" if (st == "P" and not lv) else st, counted))
    return out


def credited_seconds(db: Session, intervals: list[tuple[float, float]],
                     settings: dict | None = None) -> dict[str, dict]:
    """タイマーの区間の集まりのうち、数える秒数を日ごとに {日付: {"measured": 秒, "credited": 秒, "states": {...}}}。
    在席判定がオフの日・試運転の日はタイマーの秒をそのまま数える。数える前に、いま途中の5分の区切りの写真の疑いも判定する"""
    out: dict[str, dict] = {}
    for d, _m, ov, key, counted in minute_detail(db, intervals, settings):
        e = out.setdefault(d, {"measured": 0.0, "credited": 0.0,
                               "states": {"P": 0, "A": 0, "D": 0, "N": 0, "L": 0, "X": 0}})
        e["measured"] += ov
        if counted:
            e["credited"] += ov
        e["states"][key] += 1
    return out


def mark_not_study(db: Session, day: str, minutes: list[str]) -> int:
    """「勉強ではない」と本番で判定した分（"HH:MM"）を X にする（services/activity が呼ぶ。commit は呼び出し側）。
    X の分は在席判定の段階にかかわらず数えない（credited_seconds）。書いた分の数を返す"""
    n = 0
    for m in sorted(set(minutes)):
        row = db.get(models.PresenceMinute, (day, m))
        if row is None:
            row = models.PresenceMinute(date=day, minute=m, state="X", samples=0, detected=0, dark=0,
                                        liveness_ok=True)
            db.add(row)
        row.state = "X"
        n += 1
    db.flush()
    return n


def minute_states(db: Session, first_min: int, last_min: int) -> list[tuple[int, str, bool]]:
    """分の番号（UNIX 秒 // 60）first_min〜last_min の [(番号, 状態, 写真の疑いが無いか)]（古い順。記録の無い分は N）。
    自動のタイマー（services/autotimer）が、始める・止めるの判断に使う"""
    out = []
    rows: dict[str, dict] = {}
    for m in range(int(first_min), int(last_min) + 1):
        d, hm = _minute_key(m * 60)
        if d not in rows:
            rows[d] = day_rows(db, d)
        r = rows[d].get(hm)
        out.append((m, r.state if r is not None else "N", True if r is None else bool(r.liveness_ok)))
    return out


def face_recent(now_ts: float | None = None, within_sec: float = WORKER_STALE_SEC) -> bool:
    """最後のサンプルで顔が見つかっていて、それが within_sec 秒以内か（自動のタイマーがスマホの判定の数値を頼むかに使う）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        last = dict(_last)
    return bool(last["ts"]) and now_ts - last["ts"] <= within_sec and last["state"] == "face"


def sec_to_min(sec: float) -> int:
    return int(round(sec, 3) // 60)


def credited_parts(db: Session, parts: list[tuple[str, int, str]], intervals: list[tuple[float, float]],
                   settings: dict | None = None) -> list[int]:
    """record_session 用：日ごとに分けた記録 [(日時, 分, 日付)] のそれぞれに数える分（各記録の分を超えない）"""
    by_day = credited_seconds(db, intervals, settings)
    return [min(int(mins), sec_to_min(by_day.get(day, {}).get("credited", 0.0))) for _w, mins, day in parts]


def credited_minutes_for(db: Session, start_ts: float, end_ts: float, measured_minutes: int,
                         day: str | None = None) -> int:
    """計測中の分（まだ記録になっていない）のうち、その日に数える分（measured_minutes を超えない）"""
    day = day or clock.today_str()
    sec = credited_seconds(db, [(start_ts, end_ts)]).get(day, {}).get("credited", 0.0)
    return min(int(measured_minutes), sec_to_min(sec))


# ---------- いまの様子（アプリ・小窓の注意書き） ----------
def status_now(db: Session, now_ts: float | None = None, settings: dict | None = None) -> dict:
    """在席の確かめのいまの様子 {"gating", "mode", "mode_label", "code", "label", "warn"}。
    gating：席にいた分だけを数える日か（本番）。mode：off／trial（試運転）／on（本番）
    code：off（オフ）／paused（授業・面接の前後などカメラを使わない時間）／unavailable（カメラが使えない）／
          dark（暗すぎる）／no_face（顔が映っていない）／ok（席にいると判定できている）／starting（まだサンプルが無い）
    warn：小窓・アプリに出す短い注意（本番で数えていないとき）。ok・off・試運転なら空"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    settings = crud.get_all_settings(db) if settings is None else settings
    day = clock.today_str()
    gating = gating_on(settings, day)
    mode = mode_info(settings, day)
    with _lock:
        last = dict(_last)
        mon = dict(_monitor)
    th = thresholds(settings)
    out = {"gating": gating, "mode": mode["mode"], "mode_label": mode["mode_label"],
           "brightness": last["brightness"], "score": last["score"],
           "last_sample_age": (round(now_ts - last["ts"], 1) if last["ts"] else None),
           "dark_threshold": th["dark"], "score_threshold": th["score"]}
    if mode["mode"] == "off":
        return {**out, "code": "off", "label": mode["mode_label"], "warn": ""}
    ms = mon["state"]
    if ms is not None and now_ts - mon["at"] <= MONITOR_STALE_SEC and not ms.get("monitor"):
        lab = ms.get("label") or "カメラを使わない時間"
        code, on_label, warn, seen = ("paused", f"{lab}：この間のタイマーの分は数えません",
                                      "いまは数えません（カメラを使わない時間）", f"{lab}（カメラを使いません）")
    elif not last["ts"] or now_ts - last["ts"] > WORKER_STALE_SEC:
        code = "unavailable" if last["ts"] or ms is not None else "starting"
        on_label = "カメラが使えません：タイマーの分を数えていません（カメラの接続・他のアプリの使用を確認）"
        warn, seen = "カメラが使えません（数えていません）", "カメラが使えません（接続・他のアプリの使用を確認）"
    elif last["state"] == "dark":
        code, on_label = "dark", "暗すぎます（カバーを確認）：タイマーの分を数えていません"
        warn, seen = "カメラが暗い（カバー？）・数えていません", "暗すぎます（カバーを確認）"
    elif last["state"] == "no_face":
        code, on_label = "no_face", "顔が見つかりません：席を離れている分は数えません"
        warn, seen = "顔が映っていません", "顔が見つかりません"
    else:
        code, on_label, warn, seen = "ok", "在席と判定できています", "", "在席と判定できています"
    if not gating:   # 試運転：判定は表示だけ。数え方は変えないので注意（オレンジ）は出さない
        return {**out, "code": code, "label": f"{mode['mode_label']}。いまの判定：{seen}", "warn": ""}
    return {**out, "code": code, "label": on_label, "warn": warn}


# ---------- 調整（10分の案内つき） ----------
CALIBRATION_PHASES = (   # (名前, 分, 画面に出す案内, 席にいる段階か)
    ("sit", 3, "いつものように座って作業してください", True),
    ("notes", 2, "手元のノート・資料を見てください（下を向く）", True),
    ("edges", 2, "画面の端（左右・上下）を見てください", True),
    ("leave", 2, "席を離れてください（カメラに映らない所へ）", False),
    ("cover", 1, "カメラのカバーを閉じてください（無ければ手でふさぐ）", False),
)
CALIBRATION_TOTAL_MIN = sum(p[1] for p in CALIBRATION_PHASES)


def calibration_phase(elapsed_sec: float) -> dict | None:
    """調整を始めてからの秒数 → いまの段階 {name, index, guide, present, remaining_sec}（終わっていれば None）"""
    t = 0.0
    for i, (name, mins, guide, present) in enumerate(CALIBRATION_PHASES):
        if elapsed_sec < t + mins * 60:
            return {"name": name, "index": i, "guide": guide, "present": present,
                    "phase_remaining_sec": int(t + mins * 60 - elapsed_sec),
                    "remaining_sec": int(CALIBRATION_TOTAL_MIN * 60 - elapsed_sec)}
        t += mins * 60
    return None


def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    v = sorted(vals)
    return v[min(len(v) - 1, max(0, int(q * (len(v) - 1) + 0.5)))]


def suggest_thresholds(samples: list[dict]) -> dict:
    """調整のサンプル [{phase, score, brightness}] → 基準の案 {score, dark, rates, notes}。
    確からしさ：席にいる段階（座る・手元・画面の端）で顔ありになる割合が最も高く、離れた段階で顔ありになる割合が
    2% 以下の基準のうち、いちばん高いもの。暗さ：カバーの明るさと座っている明るさの間"""
    by = {p[0]: [s for s in samples if s.get("phase") == p[0]] for p in CALIBRATION_PHASES}
    present = [s for p in CALIBRATION_PHASES if p[3] for s in by[p[0]]]
    leave = by["leave"]
    notes = []
    best = None
    lo, hi = policy.PRESENCE_SCORE_RANGE
    cands = [round(lo + 0.05 * i, 2) for i in range(int(round((hi - lo) / 0.05)) + 1)]
    for t in cands:
        hit = sum(1 for s in present if float(s.get("score") or 0) >= t) / len(present) if present else 0.0
        fp = sum(1 for s in leave if float(s.get("score") or 0) >= t) / len(leave) if leave else 0.0
        if fp > 0.02:
            continue
        if best is None or hit > best[1] + 1e-9 or (abs(hit - best[1]) <= 1e-9 and t > best[0]):
            best = (t, hit)
    score = best[0] if best else policy.PRESENCE_SCORE_THRESHOLD
    if not present:
        notes.append("席にいる段階のサンプルがありません（ワーカー・カメラを確認してください）")
    elif best is None:
        notes.append("席を離れていても顔ありになることがあります（背景のポスター・写真など）。基準は変えません")
        score = policy.PRESENCE_SCORE_THRESHOLD
    rates = {}
    for name, *_ in CALIBRATION_PHASES:
        xs = by[name]
        rates[name] = round(sum(1 for s in xs if float(s.get("score") or 0) >= score) / len(xs), 2) if xs else None
    if rates.get("sit") is not None and rates["sit"] < policy.PRESENCE_RATIO:
        notes.append("いつもの姿勢でも顔が半分以上の時間見つかりません。カメラの向き・高さを直してください"
                     "（「カメラの映り方を確かめる」で確認）")
    sit_b = [float(s["brightness"]) for s in by["sit"] if isinstance(s.get("brightness"), (int, float))]
    cov_b = [float(s["brightness"]) for s in by["cover"] if isinstance(s.get("brightness"), (int, float))]
    dark = float(policy.PRESENCE_DARK_BRIGHTNESS)
    sit_lo, cov_hi = _pct(sit_b, 0.1), _pct(cov_b, 0.9)
    if sit_lo is not None and cov_hi is not None:
        if cov_hi + 2 < sit_lo:
            dark = round(_clamp((cov_hi + sit_lo) / 2, *policy.PRESENCE_DARK_RANGE), 1)
        else:
            notes.append("カバーを閉じても暗くなりませんでした（カバーが無い・閉じていない）。暗さの基準は変えません")
    return {"score": score, "dark": dark, "rates": rates,
            "brightness": {"sit_p10": sit_lo, "cover_p90": cov_hi}, "notes": notes,
            "counts": {k: len(v) for k, v in by.items()}}
