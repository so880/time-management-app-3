"""📷 「勉強ではない」状態の判定（2026-11-11 依頼者の承認）：小窓のタイマーが動いている間だけ、
カメラの数値から「明らかにスマホを触っている」「大きくリクライニングしている（深くもたれた姿勢）」を判定する。

決まり（定数と判定の式は policy.py の ACTIVITY_* ／ activity_phone_sample ／ activity_recline_sample ／ activity_verdicts）
- 誤検知を出さないことが最優先。迷う（数値が足りない・基準が無い・しきい値が決まっていない）ときは勉強として数える。
  ノートを見て下を向く・考え事は勉強（スマホは「スマホらしい物＋手＋下を向く＋操作なし」の4つがそろったときだけ）
- タイマーが止まっている間（休憩・ゲーム中など）は判定しない・記録しない（評価でラベルを選んでいる間の数値だけは記録する）
- 画像は扱わない。webcam_worker が activity_vision.py で1枚から取り出した数値だけを受け取る（activity_samples）

段階（settings activity_stage。{"value", "since", "prev"} または文字列。無ければ eval）
  eval   … 評価：画面でラベル（画面で勉強／ノート／考え事／スマホ／リクライニング）を選んでいる間、約2秒ごとの数値と
            ラベルを記録するだけ。タイマーの間も判定しない
  record … 記録だけ：タイマーの間に判定して記録し、小窓に「合っていましたか（はい／いいえ）」を出すだけ。
            表示もタイマーの停止もしない。数え方も変わらない
  on     … 本番：判定したら小窓が全画面の表示を出し、タイマーを止める（ふつうの止め方：/api/widget/command の stop）。
            判定した分は presence_minutes を X にして、勉強時間・習慣の数える分に入れない（services/presence）
  本番から戻す・しきい値を甘くする（判定が出にくくなる）変更は、制限を弱める変更：制限中は 423、そうでなければ翌日から
  （activity_api。PROTECTED_SETTING_KEYS に入れて /api/settings からは書けない）。誤った判定を本人の申告で取り消す道は無い
  （「いいえ」は記録して、しきい値の見直しに使うだけ）

しきい値（settings activity_thresholds。{"value": {しきい値…, "baseline": 基準}, "since", "prev"}）
  基準（baseline）は評価の「画面で勉強」の数値の中央値（顔の大きさ・肩幅・頭の角度・顔と肩の縦の差・顔の高さ）。
  案は評価の記録から作る（suggest：勉強のラベルの分を1分も「勉強ではない」にしない値のうち、さらに1段階
  判定が出やすい側にしても誤検知が0のものだけを選ぶ）。当てはめるのは本人

メモリ（本体は1つのプロセスで動く前提。_lock で守る。本体を再起動すると消える）
  小窓のタイマーの様子（widget_api が ping・状態の知らせのたびに知らせる）・評価で選んでいるラベル・
  小窓へのお知らせ（記録だけ＝質問、本番＝全画面の表示）・同じサンプルを二度記録しないための時刻

自動のタイマー（services/autotimer。2026-11-19 依頼者の決定）のための見張り
  自動のタイマーは「スマホ・深くもたれた姿勢と判定されていない」ことを始める条件にするので、しきい値（基準）が
  当てはめられていれば、タイマーが動いていない間も、席にいるときだけ数値を頼む（note_watch）。
  見張りの間の数値は DB に書かず、各サンプルの判定の候補（スマホ／リクライニング／なし）だけをメモリに残す（_watch_buf）。
  段階（評価・記録だけ・本番）にかかわらず使う。お知らせ・X は出さない（それは今までどおりタイマーの間の記録だけ・本番の判定）
"""
import itertools
import statistics
import threading
from collections import deque
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import clock, crud, models, policy
from . import presence

KEY_STAGE = "activity_stage"
KEY_THRESHOLDS = "activity_thresholds"
SETTING_KEYS = (KEY_STAGE, KEY_THRESHOLDS)

FEATURES = ("face_score", "face_w", "face_cx", "face_cy", "pose_score", "shoulder_w", "shoulder_cy",
            "head_pitch", "head_drop", "hands", "phone_score", "phone_hand", "idle_sec")
BASELINE_KEYS = ("face_w", "shoulder_w", "head_pitch", "head_drop", "face_cy")
LABEL_NAMES = {"screen": "画面で勉強", "notes": "ノート", "think": "考え事", "phone": "スマホ",
               "recline": "リクライニング"}
KIND_NAMES = {"phone": "スマホを触っている", "recline": "深くもたれた姿勢"}
STAGE_NAMES = {"eval": "評価", "record": "記録だけ", "on": "本番"}

MAX_SAMPLE_AGE_SEC = 90       # これより古いサンプル（送り直しの遅れ）は受け付けない
TIMER_STALE_SEC = 60          # 小窓の知らせがこれ以上来なければ「タイマーは動いていない」とみなす（ping は20秒ごと）
TIMER_START_SLACK_SEC = 2     # タイマーを始めた時刻より少し前のサンプルまでは、その計測の中とみなす（時計の小さな差）
EVAL_HEARTBEAT_SEC = 15       # 評価の画面がこれ以上ラベルを送ってこなければ、ラベルを止める（画面を閉じた）
EVAL_MAX_SEC = 60 * 60        # 1回のラベルを続けられる長さ（付けたままの放置を防ぐ）
DECIDE_DELAY_SEC = 20         # 分が終わってからこの秒数たったら、その分を判定する（サンプルは10秒ごとにまとめて届く）
LOOKBACK_MIN = 30             # 判定に読む直近の分数
BLOCK_TTL_SEC = 120           # 本番の全画面の表示を小窓に渡し続ける長さ
SEEN_KEEP = 600               # 同じ時刻のサンプルを二度記録しないために覚えておく数
EVAL_MIN_STUDY_MIN = 10       # しきい値の案を出すのに要る「勉強のラベル」の分数
# しきい値の案を探す候補（判定が出にくい＝甘い側から順）
GRID = {"phone_score": [0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55, 0.5],
        "pitch_down": [0.5, 0.45, 0.4, 0.35, 0.3, 0.25, 0.2, 0.15, 0.1, 0.05],
        "face_ratio": [0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95],
        "shoulder_ratio": [0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95],
        "pitch_up": [0.3, 0.2, 0.1, None],
        "drop_delta": [0.3, 0.2, 0.1, None]}

_lock = threading.Lock()
_timer: dict = {"running": False, "started_at": None, "stopped_at": None, "at": 0.0}
_eval: dict = {"label": "", "since": 0.0, "seen": 0.0}
_notice: dict = {}
_seen: deque = deque(maxlen=SEEN_KEEP)
_cleanup: dict = {"day": ""}
WATCH_TTL_SEC = 30            # 自動のタイマーが見張りを頼んでから、この秒数たっても頼み直されなければ止める
WATCH_KEEP_SEC = 40 * 60      # 見張りの候補をメモリに残す長さ
_watch: dict = {"until": 0.0}
_watch_buf: deque = deque()   # (時刻, 候補 "phone" / "recline" / "")


def reset_memory() -> None:
    """メモリの記録を捨てる（テスト用）"""
    with _lock:
        _timer.update({"running": False, "started_at": None, "stopped_at": None, "at": 0.0})
        _eval.update({"label": "", "since": 0.0, "seen": 0.0})
        _notice.clear()
        _seen.clear()
        _cleanup["day"] = ""
        _watch["until"] = 0.0
        _watch_buf.clear()


# ---------- 自動のタイマーのための見張り ----------
def note_watch(on: bool, now_ts: float | None = None) -> None:
    """自動のタイマーが「スマホの判定の数値がほしい」と頼む（WATCH_TTL_SEC ごとに頼み直す。止めるときは False）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        _watch["until"] = now_ts + WATCH_TTL_SEC if on else 0.0


def watching(now_ts: float | None = None) -> bool:
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        return now_ts < _watch["until"]


def watch_minutes(first_min: int, last_min: int) -> list[tuple[int, int, int, int]]:
    """見張りの候補を分ごとに [(分の番号, サンプル数, スマホの候補の数, リクライニングの候補の数)]（サンプルのある分だけ。古い順）。
    policy.activity_verdicts にそのまま渡せる形"""
    by: dict[int, list[int]] = {}
    with _lock:
        rows = list(_watch_buf)
    for ts, cand in rows:
        m = int(ts // 60)
        if first_min <= m <= last_min:
            e = by.setdefault(m, [0, 0, 0])
            e[0] += 1
            e[1] += 1 if cand == "phone" else 0
            e[2] += 1 if cand == "recline" else 0
    return [(m, *by[m]) for m in sorted(by)]


# ---------- 設定（弱める変更は翌日から） ----------
def _effective(raw, default, day: str) -> tuple:
    """{"value", "since", "prev"} か、そのままの値 → (今日の有効値, 翌日からの値 or None, since)"""
    if isinstance(raw, dict) and "value" in raw:
        since = str(raw.get("since") or "")
        if since and day < since:
            return raw.get("prev", default), raw.get("value"), since
        return raw.get("value", default), None, ""
    return (default if raw is None else raw), None, ""


def stage_info(settings: dict, day: str | None = None) -> dict:
    """今日の段階 {"stage", "stage_label", "pending", "since"}（pending＝翌日からの段階。無ければ None）"""
    eff, pend, since = _effective(settings.get(KEY_STAGE), "eval", day or clock.today_str())
    stage = eff if eff in policy.ACTIVITY_STAGES else "eval"
    pending = pend if pend in policy.ACTIVITY_STAGES else None
    return {"stage": stage, "stage_label": STAGE_NAMES[stage], "pending": pending, "since": since}


def stage_change(settings: dict, new: str, today: str | None = None) -> tuple[object, bool]:
    """activity_stage に書く値と、それが「弱める変更」（本番から戻す）か。本番から戻すのは翌日から、それ以外はすぐ"""
    today = today or clock.today_str()
    cur = stage_info(settings, today)["stage"]
    if cur == "on" and new != "on":
        return {"value": new, "since": clock.shift_day(today, 1), "prev": "on"}, True
    return new, False


def _clean_thresholds(raw) -> dict:
    out = dict(policy.ACTIVITY_THRESHOLDS_DEFAULT)
    if isinstance(raw, dict):
        for key, (lo, hi) in policy.ACTIVITY_THRESHOLD_RANGES.items():
            if key not in raw:
                continue
            v = raw.get(key)
            if v is None:
                out[key] = None
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                out[key] = round(max(lo, min(hi, float(v))), 3)
    return out


def _clean_baseline(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    out = {k: round(float(raw[k]), 4) for k in BASELINE_KEYS
           if isinstance(raw.get(k), (int, float)) and not isinstance(raw.get(k), bool)}
    return out or None


def thresholds(settings: dict, day: str | None = None) -> dict:
    """今日のしきい値 {"phone_score", …, "baseline": 基準 or None, "pending": 翌日からの値 or None, "since"}"""
    eff, pend, since = _effective(settings.get(KEY_THRESHOLDS), {}, day or clock.today_str())
    eff = eff if isinstance(eff, dict) else {}
    out = {**_clean_thresholds(eff), "baseline": _clean_baseline(eff.get("baseline"))}
    out["pending"] = None
    if isinstance(pend, dict):
        out["pending"] = {**_clean_thresholds(pend), "baseline": _clean_baseline(pend.get("baseline"))}
    out["since"] = since
    return out


def thresholds_change(settings: dict, new: dict, baseline: dict | None = None,
                      today: str | None = None) -> tuple[dict, bool]:
    """activity_thresholds に書く値と、それが「弱める変更」か。弱める変更＝本番の日に、しきい値を甘くする
    （policy.activity_threshold_looser）か、基準を作り直す（基準が変わると判定がどちらに動くか決まらないので甘くする側に扱う）。
    弱める変更は翌日から（prev＝今の値）、それ以外はすぐ"""
    today = today or clock.today_str()
    cur = thresholds(settings, today)
    cur_th = {k: cur[k] for k in policy.ACTIVITY_THRESHOLD_RANGES}
    new_th = _clean_thresholds({**cur_th, **(new or {})})
    new_base = _clean_baseline(baseline) if baseline is not None else cur["baseline"]
    value = {**new_th, "baseline": new_base}
    looser = policy.activity_threshold_looser(cur_th, new_th) or (cur["baseline"] is not None
                                                                  and new_base != cur["baseline"])
    if looser and stage_info(settings, today)["stage"] == "on":
        return {"value": value, "since": clock.shift_day(today, 1),
                "prev": {**cur_th, "baseline": cur["baseline"]}}, True
    return {"value": value, "since": "", "prev": None}, False


# ---------- メモリ：小窓のタイマー・評価のラベル・小窓へのお知らせ ----------
def note_timer(running: bool, started_at: float | None, now_ts: float | None = None) -> None:
    """小窓の ping・状態の知らせのたびに widget_api が呼ぶ（タイマーが動いているか・始めた時刻）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        if running:
            _timer.update({"running": True, "started_at": started_at if started_at is not None else now_ts,
                           "stopped_at": None, "at": now_ts})
        else:
            if _timer["running"]:
                _timer["stopped_at"] = now_ts
            _timer.update({"running": False, "at": now_ts})


def timer_span(now_ts: float | None = None) -> tuple[float, float] | None:
    """いま動いている小窓のタイマーの (始めた時刻, 今)。動いていなければ None"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        t = dict(_timer)
    if not t["running"] or now_ts - t["at"] > TIMER_STALE_SEC or t["started_at"] is None:
        return None
    return float(t["started_at"]), now_ts


def set_eval_label(label: str, now_ts: float | None = None) -> str:
    """評価の画面が約2秒ごとに送る、いま選んでいるラベル（"" で止める）。いまのラベルを返す"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    label = label if label in policy.ACTIVITY_LABELS else ""
    with _lock:
        if label != _eval["label"]:
            _eval.update({"label": label, "since": now_ts if label else 0.0})
        _eval["seen"] = now_ts
    return label


def eval_label(now_ts: float | None = None) -> dict:
    """いまの評価のラベル {"label", "since"}（画面が閉じられた・長すぎたら止める）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        if _eval["label"] and (now_ts - _eval["seen"] > EVAL_HEARTBEAT_SEC or now_ts - _eval["since"] > EVAL_MAX_SEC):
            _eval.update({"label": "", "since": 0.0})
        return {"label": _eval["label"], "since": _eval["since"]}


def wanted(settings: dict, now_ts: float | None = None) -> dict:
    """ワーカーが約2秒ごとに聞く：いま数値を取るか。
    active：評価のラベルを選んでいる、または（段階が記録だけ・本番 かつ 基準がある かつ 小窓のタイマーが動いている）。
    full：評価の間は全部のモデルを毎回動かす（それ以外は重いモデルを間引く：activity_vision.should_look_for_phone）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    lab = eval_label(now_ts)["label"]
    st = stage_info(settings)["stage"]
    th = thresholds(settings)
    base = th["baseline"]
    judging = st in ("record", "on") and base is not None and timer_span(now_ts) is not None
    watch = base is not None and watching(now_ts)   # 自動のタイマーの見張り（しきい値が当てはめられているときだけ）
    return {"active": bool(lab) or judging or watch, "full": bool(lab), "stage": st, "label": lab,
            "base_pitch": (base or {}).get("head_pitch"),
            "rules": {"idle_sec": policy.ACTIVITY_PHONE_MIN_IDLE_SEC, "pitch_gate": policy.ACTIVITY_PITCH_GATE,
                      "phone_gate": policy.ACTIVITY_PHONE_GATE_SCORE, "hand_margin": policy.ACTIVITY_HAND_MARGIN},
            "sample_sec": policy.ACTIVITY_SAMPLE_SEC}


def widget_notice(now_ts: float | None = None) -> dict | None:
    """小窓に渡すお知らせ（/api/widget/command の返事に付ける）。
    記録だけ：{"ask": true}（はい／いいえを聞く。ACTIVITY_ASK_TTL_SEC まで）、本番：{"block": true}（全画面の表示）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _lock:
        n = dict(_notice)
    if not n:
        return None
    ttl = BLOCK_TTL_SEC if n["stage"] == "on" else policy.ACTIVITY_ASK_TTL_SEC
    if now_ts - n["at"] > ttl or (n["stage"] != "on" and n.get("answered")):
        return None
    return {"id": n["id"], "kind": n["kind"], "kind_label": KIND_NAMES[n["kind"]], "stage": n["stage"],
            "ask": n["stage"] == "record", "block": n["stage"] == "on",
            "close_sec": policy.ACTIVITY_OVERLAY_CLOSE_SEC}


def claim_stop(notice_id: str) -> bool:
    """本番のお知らせで、小窓のタイマーを止める指示をまだ出していなければ True（1回だけ）"""
    with _lock:
        if _notice.get("id") != notice_id or _notice.get("stage") != "on" or _notice.get("stop_sent"):
            return False
        _notice["stop_sent"] = True
        return True


# ---------- サンプルを受け取る ----------
def _minute_key(ts: float) -> tuple[str, str]:
    d = datetime.fromtimestamp(ts)
    return d.date().isoformat(), d.strftime("%H:%M")


def _feature(s: dict, key: str):
    v = s.get(key)
    if key == "phone_hand":
        return bool(v) if isinstance(v, bool) else None
    if key == "hands":
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def record_samples(db: Session, samples: list[dict], now_ts: float | None = None) -> dict:
    """ワーカーの数値 [{ts, face_score, …, idle_sec}] を記録し、終わった分を判定する（commit は呼び出し側）。
    記録するのは、小窓のタイマーが動いている間（段階が記録だけ・本番）のものと、評価のラベルを選んでいる間のものだけ。
    カメラを使ってはいけない時間（授業・面接の前後・特例）のものは記録しない。戻り値 {"accepted", "events"}"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    settings = crud.get_all_settings(db)
    stage = stage_info(settings)["stage"]
    th = thresholds(settings)
    base = th["baseline"]
    lab = eval_label(now_ts)["label"]
    span = timer_span(now_ts)
    judging = stage in ("record", "on") and base is not None
    watch = base is not None and watching(now_ts)
    accepted = 0
    if presence.camera_allowed(now_ts):
        for s in sorted(samples, key=lambda x: float(x.get("ts") or 0)):
            try:
                ts = float(s.get("ts"))
            except (TypeError, ValueError):
                continue
            if not (now_ts - MAX_SAMPLE_AGE_SEC <= ts <= now_ts + 2):
                continue
            stamp = round(ts, 1)
            with _lock:
                if stamp in _seen:
                    continue
                _seen.append(stamp)
            in_timer = span is not None and span[0] - TIMER_START_SLACK_SEC <= ts <= span[1] + 2
            f = {k: _feature(s, k) for k in FEATURES}
            cand = ""
            if policy.activity_phone_sample(f, th, base):
                cand = "phone"
            elif policy.activity_recline_sample(f, th, base):
                cand = "recline"
            if watch:
                with _lock:   # 自動のタイマーの見張り：候補だけをメモリに残す（DB には書かない）
                    _watch_buf.append((ts, cand))
                    while _watch_buf and _watch_buf[0][0] < now_ts - WATCH_KEEP_SEC:
                        _watch_buf.popleft()
            if judging and in_timer:
                row_stage = stage
            elif lab:
                row_stage = "eval"
            else:
                continue   # タイマーが止まっている・評価もしていない：記録しない（判定しない）
            db.add(models.ActivitySample(date=_minute_key(ts)[0], ts=ts, stage=row_stage, label=lab, cand=cand,
                                         verdict="", answer="", **f))
            accepted += 1
    db.flush()
    events = decide(db, now_ts)
    cleanup(db)
    return {"accepted": accepted, "events": events}


# ---------- 判定（1分ごと） ----------
def _minutes_of(rows: list) -> tuple[list[tuple[int, int, int, int]], dict[int, list]]:
    by: dict[int, list] = {}
    for r in rows:
        by.setdefault(int(r.ts // 60), []).append(r)
    mins = []
    for m in sorted(by):
        rs = by[m]
        mins.append((m, len(rs), sum(1 for r in rs if r.cand == "phone"), sum(1 for r in rs if r.cand == "recline")))
    return mins, by


def decide(db: Session, now_ts: float | None = None) -> list[dict]:
    """直近 LOOKBACK_MIN 分の、タイマーの間の数値（段階が記録だけ・本番）で、終わった分を判定する。
    新しく決まった分の行に verdict を書き、新しい出来事（前の分の続きでないもの）ごとに：
    記録だけ → 小窓に「合っていましたか」を出す、本番 → その分を X（数えない）にし、小窓に全画面の表示とタイマーの停止を渡す。
    戻り値＝新しい出来事 [{"id", "kind", "stage", "minutes"}]"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    since = now_ts - LOOKBACK_MIN * 60
    rows = db.execute(select(models.ActivitySample).where(
        models.ActivitySample.ts >= since, models.ActivitySample.stage.in_(("record", "on")))
        .order_by(models.ActivitySample.ts)).scalars().all()
    if not rows:
        return []
    mins, by = _minutes_of(rows)
    complete = [i for i, (m, *_r) in enumerate(mins) if (m + 1) * 60 + DECIDE_DELAY_SEC <= now_ts]
    if not complete:
        return []
    mins = mins[:complete[-1] + 1]
    verdicts = policy.activity_verdicts(mins)
    events: list[dict] = []
    for i, ((m, *_r), v) in enumerate(zip(mins, verdicts)):
        rs = by[m]
        if not v or any(r.verdict for r in rs):
            continue
        for r in rs:
            r.verdict = v
        stage = "on" if any(r.stage == "on" for r in rs) else "record"
        prev_same = i > 0 and mins[i - 1][0] == m - 1 and verdicts[i - 1] == v
        if prev_same and events and events[-1]["kind"] == v and events[-1]["last"] == m - 1:
            events[-1]["minutes"].append(m)
            events[-1]["last"] = m
            events[-1]["stage"] = "on" if stage == "on" or events[-1]["stage"] == "on" else "record"
        elif prev_same:
            # すでに決まった出来事の続き（同じ出来事として扱い、新しいお知らせは出さない）
            events.append({"kind": v, "minutes": [m], "last": m, "stage": stage, "continued": True})
        else:
            events.append({"kind": v, "minutes": [m], "last": m, "stage": stage, "continued": False})
    db.flush()
    out = []
    for e in events:
        days: dict[str, list[str]] = {}
        for m in e["minutes"]:
            d, hm = _minute_key(m * 60)
            days.setdefault(d, []).append(hm)
        if e["stage"] == "on":
            for d, hms in days.items():
                presence.mark_not_study(db, d, hms)
        first = _minute_key(e["minutes"][0] * 60)
        eid = f"{first[0]} {first[1]}"
        if not e["continued"]:
            with _lock:
                _notice.clear()
                _notice.update({"id": eid, "kind": e["kind"], "stage": e["stage"], "at": now_ts,
                                "answered": False, "stop_sent": False})
            out.append({"id": eid, "kind": e["kind"], "stage": e["stage"],
                        "minutes": [f"{d} {hm}" for d, hms in days.items() for hm in hms]})
    db.flush()
    return out


# ---------- 本人の答え・当たった割合 ----------
def _events_from_rows(rows: list) -> list[dict]:
    """判定の付いた行（古い順）→ 出来事 [{"id", "kind", "stage", "start", "end", "minutes", "answer"}]（続いた分を1つに）"""
    out: list[dict] = []
    last_m = None
    for r in rows:
        if not r.verdict:
            continue
        m = int(r.ts // 60)
        cur = out[-1] if out else None
        if cur is not None and cur["kind"] == r.verdict and last_m is not None and m - last_m <= 1:
            if m != last_m:
                cur["minutes"] += 1
                cur["end"] = _minute_key(m * 60)[1]
        else:
            d, hm = _minute_key(m * 60)
            cur = {"id": f"{d} {hm}", "date": d, "kind": r.verdict, "kind_label": KIND_NAMES.get(r.verdict, r.verdict),
                   "stage": r.stage, "start": hm, "end": hm, "minutes": 1, "answer": ""}
            out.append(cur)
        if r.stage == "on":
            cur["stage"] = "on"
        if r.answer:
            cur["answer"] = r.answer
        last_m = m
    return out


def events(db: Session, days: int = 30, now: datetime | None = None) -> list[dict]:
    """直近 days 日の判定の出来事（新しい順）"""
    first = clock.shift_day(clock.today_str(now), -(days - 1))
    rows = db.execute(select(models.ActivitySample).where(
        models.ActivitySample.date >= first, models.ActivitySample.verdict != "")
        .order_by(models.ActivitySample.ts)).scalars().all()
    return list(reversed(_events_from_rows(rows)))


def answer(db: Session, event_id: str, value: str) -> int:
    """「合っていましたか」の答え（yes / no）を、その出来事の行に書く（commit は呼び出し側）。書いた行の数を返す。
    答えは記録してしきい値の見直しに使うだけで、判定・数え方は変えない（本番の判定を取り消す道にしない）"""
    value = "yes" if value == "yes" else "no"
    try:
        start = datetime.strptime(event_id, "%Y-%m-%d %H:%M")
    except ValueError:
        return 0
    rows = db.execute(select(models.ActivitySample).where(
        models.ActivitySample.date == start.date().isoformat(), models.ActivitySample.verdict != "",
        models.ActivitySample.ts >= start.timestamp()).order_by(models.ActivitySample.ts)).scalars().all()
    evs = _events_from_rows(rows)
    if not evs or evs[0]["id"] != event_id:
        return 0
    ev = evs[0]
    n = 0
    end_m = int(start.timestamp() // 60) + ev["minutes"]
    for r in rows:
        if int(r.ts // 60) >= end_m:
            break
        if r.verdict == ev["kind"]:
            r.answer = value
            n += 1
    with _lock:
        if _notice.get("id") == event_id:
            _notice["answered"] = True
    db.flush()
    return n


def accuracy(evs: list[dict]) -> dict:
    """出来事の答えの数と、当たった割合（はい ÷ 答えた数。答えが無ければ None）を段階ごとに"""
    out = {}
    for stage in ("record", "on"):
        xs = [e for e in evs if e["stage"] == stage]
        yes = sum(1 for e in xs if e["answer"] == "yes")
        no = sum(1 for e in xs if e["answer"] == "no")
        out[stage] = {"events": len(xs), "yes": yes, "no": no, "unanswered": len(xs) - yes - no,
                      "rate": round(yes / (yes + no), 3) if yes + no else None}
    return out


# ---------- 評価の記録：ラベル別の分数・混同行列・しきい値の案 ----------
def _label_groups(rows: list) -> list[dict]:
    """ラベルの付いた行（古い順）→ (分, ラベル) ごとのまとまり [{"m", "label", "rows"}]（サンプルが足りない分は除く）"""
    groups: list[dict] = []
    for r in rows:
        m = int(r.ts // 60)
        if groups and groups[-1]["m"] == m and groups[-1]["label"] == r.label:
            groups[-1]["rows"].append(r)
        else:
            groups.append({"m": m, "label": r.label, "rows": [r]})
    return [g for g in groups if len(g["rows"]) >= policy.ACTIVITY_MIN_SAMPLES_PER_MIN]


def _row_features(r) -> dict:
    return {k: getattr(r, k) for k in FEATURES}


def labeled_rows(db: Session, days: int = policy.ACTIVITY_KEEP_LABELED_DAYS, now: datetime | None = None) -> list:
    first = clock.shift_day(clock.today_str(now), -(days - 1))
    return db.execute(select(models.ActivitySample).where(
        models.ActivitySample.date >= first, models.ActivitySample.label != "")
        .order_by(models.ActivitySample.ts)).scalars().all()


def _matrix(groups: list[dict], verdicts: list[str]) -> dict:
    mat = {lab: {"study": 0, "phone": 0, "recline": 0} for lab in policy.ACTIVITY_LABELS}
    for g, v in zip(groups, verdicts):
        if g["label"] in mat:
            mat[g["label"]][v or "study"] += 1
    return mat


def _summary(mat: dict) -> dict:
    study = sum(sum(mat[lab].values()) for lab in policy.ACTIVITY_STUDY_LABELS)
    fp = sum(mat[lab]["phone"] + mat[lab]["recline"] for lab in policy.ACTIVITY_STUDY_LABELS)
    out = {"study_minutes": study, "study_false": fp, "study_false_rate": round(fp / study, 3) if study else None}
    for kind in ("phone", "recline"):
        n = sum(mat[kind].values())
        out[f"{kind}_minutes"] = n
        out[f"{kind}_found"] = mat[kind][kind]
        out[f"{kind}_found_rate"] = round(mat[kind][kind] / n, 3) if n else None
    return out


def report(db: Session, th: dict | None = None, now: datetime | None = None) -> dict:
    """評価の記録の、ラベル別の分数と混同行列（1分単位。行＝ラベル、列＝判定：勉強として数える／スマホ／リクライニング）。
    th を渡さなければ今日のしきい値・基準で計算する"""
    th = th or thresholds(crud.get_all_settings(db))
    base = th.get("baseline")
    groups = _label_groups(labeled_rows(db, now=now))
    minutes = []
    for g in groups:
        fs = [_row_features(r) for r in g["rows"]]
        minutes.append((g["m"], len(fs), sum(1 for f in fs if policy.activity_phone_sample(f, th, base)),
                        sum(1 for f in fs if policy.activity_recline_sample(f, th, base))))
    verdicts = policy.activity_verdicts(minutes)
    mat = _matrix(groups, verdicts)
    counts = {lab: sum(mat[lab].values()) for lab in policy.ACTIVITY_LABELS}
    return {"label_minutes": counts, "matrix": mat, "summary": _summary(mat),
            "labels": [{"key": k, "name": LABEL_NAMES[k], "study": k in policy.ACTIVITY_STUDY_LABELS}
                       for k in policy.ACTIVITY_LABELS],
            "baseline_ready": base is not None}


def make_baseline(rows: list) -> tuple[dict | None, str]:
    """「画面で勉強」の数値の中央値 → 基準（足りなければ None と理由）"""
    rs = [r for r in rows if r.label == "screen"]
    base = {}
    for k in BASELINE_KEYS:
        vals = [getattr(r, k) for r in rs if isinstance(getattr(r, k), (int, float))]
        if len(vals) >= policy.ACTIVITY_BASELINE_MIN_SAMPLES:
            base[k] = round(statistics.median(vals), 4)
    if "head_pitch" not in base:
        return None, ("「画面で勉強」の記録が足りません（頭の角度が分かるサンプルが "
                      f"{policy.ACTIVITY_BASELINE_MIN_SAMPLES} 個＝約2分以上要ります）")
    return base, ""


def _masks(groups: list[dict], fn, values: list, th_key: str, base: dict, extra: dict) -> dict:
    """しきい値の候補ごとに、各まとまりで条件を満たすサンプルのビット（int）"""
    out = {}
    for v in values:
        th = {**extra, th_key: v}
        masks = []
        for g in groups:
            bits = 0
            for i, r in enumerate(g["rows"]):
                if fn(_row_features(r), th, base):
                    bits |= 1 << i
            masks.append(bits)
        out[v] = masks
    return out


def _search(groups: list[dict], kind: str, keys: list[str], masks: dict) -> dict | None:
    """しきい値の組み合わせを全部試し、勉強のラベルの分の誤検知が0で、どの条件を1段階「判定が出やすい側」に
    ずらしても誤検知が0のもの（余裕のあるもの）のうち、kind のラベルの分をいちばん多く見つけるものを選ぶ。
    同じなら判定が出にくい（甘い）側。見つからなければ None"""
    grids = [GRID[k] for k in keys]
    full = [(1 << len(g["rows"])) - 1 for g in groups]
    results: dict[tuple, tuple[int, int]] = {}

    def evaluate(idx: tuple) -> tuple[int, int]:
        if idx in results:
            return results[idx]
        mins = []
        for gi, g in enumerate(groups):
            bits = full[gi]
            for k, i in zip(keys, idx):
                bits &= masks[k][grids[keys.index(k)][i]][gi]
            hits = bits.bit_count()
            n = len(g["rows"])
            mins.append((g["m"], n, hits if kind == "phone" else 0, hits if kind == "recline" else 0))
        vs = policy.activity_verdicts(mins)
        fp = sum(1 for g, v in zip(groups, vs) if v and g["label"] in policy.ACTIVITY_STUDY_LABELS)
        found = sum(1 for g, v in zip(groups, vs) if v == kind and g["label"] == kind)
        results[idx] = (fp, found)
        return results[idx]

    best = None
    for idx in itertools.product(*[range(len(g)) for g in grids]):
        fp, found = evaluate(idx)
        if fp:
            continue
        margin_ok = True
        for j in range(len(keys)):
            if idx[j] + 1 < len(grids[j]):
                nb = list(idx)
                nb[j] += 1
                if evaluate(tuple(nb))[0]:
                    margin_ok = False
                    break
        if not margin_ok:
            continue
        # 見つけた分が多いもの、同じなら甘い側（候補の番号の合計が小さい＝判定が出にくい）
        key = (found, -sum(idx))
        if best is None or key > best[0]:
            best = (key, idx)
    if best is None:
        return None
    return {k: grids[j][best[1][j]] for j, k in enumerate(keys)} | {"found": best[0][0]}


def suggest(db: Session, now: datetime | None = None) -> dict:
    """評価の記録から、基準としきい値の案を出す（保存はしない。当てはめるのは本人：activity_api）。
    勉強のラベル（画面で勉強・ノート・考え事）の分を1分も「勉強ではない」にしない値だけを選ぶ（余裕つき）。
    案が出せない種類（ラベルが足りない・誤検知を0にできない）は、その判定を使わない（必須の条件を None）"""
    rows = labeled_rows(db, now=now)
    notes: list[str] = []
    base, why = make_baseline(rows)
    th = dict(policy.ACTIVITY_THRESHOLDS_DEFAULT)
    if base is None:
        return {"ok": False, "baseline": None, "thresholds": None, "notes": [why]}
    groups = _label_groups(rows)
    study_min = sum(1 for g in groups if g["label"] in policy.ACTIVITY_STUDY_LABELS)
    if study_min < EVAL_MIN_STUDY_MIN:
        return {"ok": False, "baseline": base, "thresholds": None,
                "notes": [f"勉強のラベル（画面で勉強・ノート・考え事）の記録が {study_min} 分です。"
                          f"誤検知が無いことを確かめるには {EVAL_MIN_STUDY_MIN} 分以上要ります"]}
    # スマホ
    keys = ["phone_score", "pitch_down"]
    masks = {k: _masks(groups, policy.activity_phone_sample, GRID[k], k, base,
                       {"phone_score": 0.0, "pitch_down": -9.0}) for k in keys}
    res = _search(groups, "phone", keys, masks)
    if res is None:
        th.update({"phone_score": None, "pitch_down": None})
        notes.append("スマホ：勉強の記録で誤検知を0にできる値がありません。スマホの判定は使いません")
    else:
        th.update({k: res[k] for k in keys})
        if not any(g["label"] == "phone" for g in groups):
            notes.append("スマホ：「スマホ」のラベルの記録がありません。誤検知しない値にしましたが、見つける力は分かりません")
    # リクライニング
    keys = ["face_ratio", "shoulder_ratio", "pitch_up", "drop_delta"]
    loose = {"face_ratio": 9.0, "shoulder_ratio": 9.0, "pitch_up": None, "drop_delta": None}
    masks = {k: _masks(groups, policy.activity_recline_sample, GRID[k], k, base, loose) for k in keys}
    res = _search(groups, "recline", keys, masks)
    if res is None:
        th.update({"face_ratio": None, "shoulder_ratio": None, "pitch_up": None, "drop_delta": None})
        notes.append("リクライニング：勉強の記録で誤検知を0にできる値がありません。リクライニングの判定は使いません")
    else:
        th.update({k: res[k] for k in keys})
        if not any(g["label"] == "recline" for g in groups):
            notes.append("リクライニング：「リクライニング」のラベルの記録がありません。誤検知しない値にしましたが、"
                         "見つける力は分かりません")
    th_full = {**th, "baseline": base}
    rep = report(db, th_full, now=now)
    if rep["summary"]["study_false"]:
        notes.append("案のしきい値でも勉強の記録に誤検知があります（当てはめないでください）")
    return {"ok": True, "baseline": base, "thresholds": th, "matrix": rep["matrix"], "summary": rep["summary"],
            "notes": notes}


# ---------- 古い記録の片づけ（1日1回） ----------
def cleanup(db: Session, now: datetime | None = None) -> int:
    """ラベルの無い記録は ACTIVITY_KEEP_DAYS 日、ラベルの付いた記録は ACTIVITY_KEEP_LABELED_DAYS 日より古いものを消す"""
    today = clock.today_str(now)
    with _lock:
        if _cleanup["day"] == today:
            return 0
        _cleanup["day"] = today
    t = models.ActivitySample
    plain = clock.shift_day(today, -policy.ACTIVITY_KEEP_DAYS)
    labeled = clock.shift_day(today, -policy.ACTIVITY_KEEP_LABELED_DAYS)
    n = db.execute(delete(t).where(t.label == "", t.date < plain)).rowcount or 0
    n += db.execute(delete(t).where(t.label != "", t.date < labeled)).rowcount or 0
    return n


def counts_today(db: Session, now: datetime | None = None) -> dict:
    """今日の記録の数（段階ごと）と、評価のラベルごとのサンプル数（画面の表示用）"""
    day = clock.today_str(now)
    rows = db.execute(select(models.ActivitySample.stage, models.ActivitySample.label).where(
        models.ActivitySample.date == day)).all()
    by_stage: dict[str, int] = {}
    by_label: dict[str, int] = {}
    for stage, label in rows:
        by_stage[stage] = by_stage.get(stage, 0) + 1
        if label:
            by_label[label] = by_label.get(label, 0) + 1
    return {"stage": by_stage, "label": by_label}

