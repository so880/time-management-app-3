"""📷 Webカメラ在席判定（F22）と、在席の確かめ（2026-11-10 依頼者の決定）の API。

役割
  - webcam_worker.py（PC内の常駐ワーカー）が約2秒ごとに撮って顔検出（YuNet。無ければ Haar）し、
    約10秒ごとにまとめて POST /api/presence/ping で知らせてくる（ワーカーの合言葉つき。画像はここには来ない）。
    1分ごとの判定と、タイマーの分のうち「席にいた分」を数える決まりは services/presence.py（定数は policy.py）
  - 習慣の完了・ゲームの勉強目標に数えるのは「本体が確かめたタイマーの区間 ∩ 席にいた分」（sessions.record_session）。
    カメラだけで（タイマーなしで）習慣を完了にする道は無くした（2026-11-10）
  - 監視する時間帯は 07:00〜21:00 のうち授業（時間割の「大学」＋ Googleカレンダーの【大学】）・面接などの特例・
    カメラ停止の時間を除いた時間。07:00〜21:00 の外でも、ふつうの習慣の時間帯・タイマーの計測中は監視する
    （その時間のタイマーの分を数えられるように）
  - 「カメラの映り方を確かめる」（preview）：開いている間だけ、ワーカーが約3枚/秒の小さな JPEG を送り、
    メモリにだけ置いて画面に見せる（保存しない・PC の中からだけ・Cache-Control: no-store・2分で止まる）
  - 調整（calibration）：10分の案内つき。確からしさと明るさだけを残し、基準の案を出す（当てはめるのは本人）

設定（settings テーブル。key/JSON。/api/settings からは書けない：gate_api.PROTECTED_SETTING_KEYS）
  presence_enabled     … 在席判定を使う。オンはすぐ、オフは制限中は不可（423）・翌日から（services/presence）
  presence_thresholds  … 顔の確からしさ・暗さの基準。上げるのはすぐ、下げるのは制限中は不可・翌日から
  presence_calibration … 最後の調整の結果
  presence_enforce     … 試運転→本番。調整（調整）を終えると翌日から本番（席にいた分だけを数える）。それまでは試運転
                         （判定して表示するだけ）。試運転に戻すのは制限中は不可（423）・翌日から（services/presence）
  camera_index         … 使うカメラの番号（既定 0。環境変数 FC_CAMERA_INDEX があればワーカーはそちらを優先）
  habit_options        … {習慣の番号: {off_camera, min_minutes, record_only, camera_off, since, prev}}
                         画角外・記録だけ・カメラ停止の習慣はタイマーの分だけで数える（habit_options.timer_only）。
                         そうする変更（弱める変更）は制限中は不可（423）・翌日から。カメラ停止の「カメラを開かない」はすぐ

データの置き場所
  presence_minutes（DB）… 1分ごとの判定（P/A/D/N・サンプル数・明るさの中央値・写真の疑い）。判定はここだけを使う
  logs/presence/YYYY-MM-DD.json … 以前の記録（読むだけ。DB に記録の無い日の画面の表示にだけ使う）
  カメラの画像はどこにも保存しない（時刻入り静止画 logs/webcam/ と、その一覧画像の機能は 2026-11-19 に廃止。
  以前の設定 webcam_log_* の行が settings に残っていても、どこからも読まない）
"""
import base64
import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import (clock, config, crud, life_events, life_schedule, policy, remote_access, schemas, widget_sessions,
               worker_secret)
from .database import get_db
from .services import gate, google_events, habit_options, presence, quota

router = APIRouter()
logger = logging.getLogger(__name__)

PRESENCE_DIR = config.LOG_DIR / "presence"           # 以前の在席の記録（読むだけ）

MONITOR_START = policy.MONITOR_WINDOW["start"]   # 起きている時間（policy.py。ゲームの時間帯と同じ）
MONITOR_END = policy.MONITOR_WINDOW["end"]
CLASS_KEYWORDS = ("【大学】", "大学")   # Googleカレンダーの予定名でこれを含むものは授業扱い
# 💼 面接などの予定（Google＋アプリの単発予定）の前後はカメラを強制オフ（面接アプリに影響させない。2026-11-03）
CAMERA_OFF_MARGIN_MIN = 60
# カメラを開いてはいけない理由（映り方の確認・調整も断る）
NO_CAMERA_REASONS = ("camera_off", "exempt", "class")

# 本体は1つのプロセスで動く前提（main.py の説明）。メモリの状態はロックで守る
_state_lock = threading.Lock()
# 📷 カメラの状態（メモリのみ）。画面の「カメラを確認」の結果（result）と、ワーカーの最後のサンプル（ping）は別に持つ
_cam: dict = {"test_requested": 0.0, "result": None, "ping": None}

# 📷 カメラの映り方の確認（メモリだけ。画像は保存しない）
PREVIEW_SEC = 120                 # 開いてから自動で止まるまで
PREVIEW_MAX_BYTES = 300_000       # 1枚の JPEG の上限（480px・品質70なら数十KB）
PREVIEW_STALE_SEC = 4             # 最後の画像からこれ以上たったら「カメラが使えません」
# 顔が入っていてほしい範囲（画像の幅・高さに対する割合。顔の枠の中心がこの中にあり、上下が切れていないこと）
PREVIEW_GUIDE = {"x": 0.30, "y": 0.10, "w": 0.40, "h": 0.60}
_preview: dict = {"until": 0.0, "started": 0.0, "seq": 0, "frame": None, "meta": None, "at": 0.0}

# 調整（メモリ。終わったら settings presence_calibration に確からしさ・明るさだけを残す）
_calib: dict = {"started": 0.0, "samples": []}


def reset_memory() -> None:
    """メモリの状態を捨てる（テスト用）"""
    with _state_lock:
        _cam.update({"test_requested": 0.0, "result": None, "ping": None})
        _preview.update({"until": 0.0, "started": 0.0, "seq": 0, "frame": None, "meta": None, "at": 0.0})
        _calib.update({"started": 0.0, "samples": []})


# ---------- 入口の確かめ ----------
def _require_local(request: Request) -> None:
    """PC の中からの要求だけ（スマホ・Tailscale 経由は 403）"""
    if remote_access.request_is_remote(request):
        raise HTTPException(status_code=403, detail="PC の中からだけ使えます（スマホからは使えません）")


def _require_worker(request: Request) -> None:
    """webcam_worker からの要求だけ（PC の中から、かつ合言葉が合うもの）"""
    _require_local(request)
    if not worker_secret.check(request.headers.get(worker_secret.HEADER)):
        raise HTTPException(status_code=403, detail="ワーカーの合言葉が違います")


NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


# ---------- 監視すべき時間帯か ----------
_hm_in = policy.in_window


def _google_timed_events(db: Session, day: str) -> list[dict]:
    """その日の Google の予定のうち時刻のあるもの（Google 連携が未設定・一時的な失敗は「予定なし」）"""
    try:
        return [g for g in google_events.google_events_for(db, day) or [] if not g.get("allday")]
    except Exception:
        logger.exception("Google の予定を読めません（%s）。予定なしとして扱います", day)
        return []


def class_blocks(db: Session, day: str) -> list[dict]:
    """その日の授業の時間帯（時間割の「大学」＋ Googleカレンダーの【大学】。休講は除く）"""
    out = [{"start": b["start"], "end": b["end"], "title": b["title"], "source": "timetable"}
           for b in life_schedule.blocks_for(db, day, "大学") if not b["cancelled"]]
    for g in _google_timed_events(db, day):
        if not g.get("start") or not g.get("end"):
            continue
        if any(k in str(g.get("title") or "") for k in CLASS_KEYWORDS):
            out.append({"start": g["start"], "end": g["end"], "title": g.get("title") or "", "source": "google"})
    return sorted(out, key=lambda x: x["start"])


def camera_off_windows(db: Session, day: str) -> list[dict]:
    """カメラを強制オフにする時間帯 [{start, end, title, source}]（2026-11-03）：
    1. camera_off=True の習慣（AI面接の練習など）の時間帯
    2. 面接などの予定（名前に policy.EXEMPT_KINDS を含む。Google＋アプリの単発予定）の前後 CAMERA_OFF_MARGIN_MIN 分
       ※ こちらは「24時間前に作成」の条件を付けない（カメラを止めるだけ。その間のタイマーの分は数えない）"""
    s = crud.get_all_settings(db)
    out = []
    for it in quota.habits_for_date(db, day):
        start, end = policy.norm_hm(it.start), policy.norm_hm(it.end)
        if start and end and habit_options.habit_option(s, it, day).get("camera_off"):
            out.append({"start": start, "end": end, "title": it.title, "source": "habit"})
    events = [{"title": ev["title"] or "", "start": ev["start"], "end": ev["end"]}
              for ev in life_events.list_events(day, db)]
    events += [{"title": str(g.get("title") or ""), "start": g.get("start"), "end": g.get("end")}
               for g in _google_timed_events(db, day)]
    for ev in events:
        start, end = policy.norm_hm(ev["start"]), policy.norm_hm(ev["end"])
        if not start or not end:
            continue
        if policy.is_exempt_kind(ev["title"]):
            # 前後の余白はその日の中で止める（面接などの特例と同じ policy.shift_clamped）
            out.append({"start": policy.shift_clamped(day, start, -CAMERA_OFF_MARGIN_MIN),
                        "end": policy.shift_clamped(day, end, CAMERA_OFF_MARGIN_MIN),
                        "title": ev["title"], "source": "event"})
    return sorted(out, key=lambda x: x["start"])


def _gated_habit_window_now(db: Session, settings: dict, day: str, hm: str) -> bool:
    """いま、在席で数える習慣（timer_only でないもの）の時間帯か"""
    for it in quota.habits_for_date(db, day):
        start, end = policy.norm_hm(it.start), policy.norm_hm(it.end)
        if start and end and _hm_in(hm, start, end) and not habit_options.timer_only(settings, it, day):
            return True
    return False


def _timer_running(db: Session, now_ts: float) -> bool:
    """いま PC のタイマー（小窓・アプリの集中モード）が動いているか"""
    try:
        if widget_sessions.observed_seconds(db, now_ts) > 0:
            return True
    except Exception:
        logger.exception("小窓の計測区間を読めません（動いていない扱いにします）")
    st = crud.state_view(db)
    return st.get("page") == "active" and bool(st.get("current_task")) and bool(st.get("start_time"))


def _calibrating(now_ts: float | None = None) -> bool:
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _state_lock:
        started = _calib["started"]
    return bool(started) and now_ts - started < presence.CALIBRATION_TOTAL_MIN * 60 + 30


def monitor_state(db: Session, now: datetime | None = None, with_calibration: bool = True) -> dict:
    """いま監視すべきか（ワーカーが約20秒ごとに聞く）。理由も返す（画面の表示用）"""
    now = now or clock.now()
    hm = now.strftime("%H:%M")
    day = now.date().isoformat()
    s = crud.get_all_settings(db)
    enabled = presence.enabled_on(s, day)
    # camera_ok：カメラを使ってよい時間か（在席判定・勉強ではない状態の判定に共通。授業・特例・時間外は使わない）
    base = {"in_hours": _hm_in(hm, MONITOR_START, MONITOR_END), "camera_ok": False}
    # 💼 面接の前後・AI面接の練習中はカメラを絶対に開かない（理由を先に返す）
    for w in camera_off_windows(db, day):
        if _hm_in(hm, w["start"], w["end"]):
            lab = "AI面接の練習中" if w["source"] == "habit" else f"面接の前後{CAMERA_OFF_MARGIN_MIN}分"
            return {**base, "monitor": False, "reason": "camera_off",
                    "label": f"カメラ停止（{lab}：{w['title']}）"}
    ex = gate.current_exemption(db, now)
    if ex:
        return {**base, "monitor": False, "reason": "exempt", "label": f"特例中：{ex.get('title', '')}"}
    for c in class_blocks(db, day):
        start, end = policy.norm_hm(c["start"]), policy.norm_hm(c["end"])
        if start and end and _hm_in(hm, start, end):
            return {**base, "monitor": False, "reason": "class", "label": f"授業中：{c['title']}"}
    if with_calibration and _calibrating(now.timestamp()):
        return {**base, "camera_ok": True, "monitor": True, "reason": "calibration", "label": "調整中"}
    if not base["in_hours"]:
        if enabled and (_gated_habit_window_now(db, s, day, hm) or _timer_running(db, now.timestamp())):
            return {**base, "camera_ok": True, "monitor": True, "reason": "work",
                    "label": "監視中（習慣の時間帯・タイマーの計測中）"}
        return {**base, "monitor": False, "reason": "outside",
                "label": f"監視時間外（{MONITOR_START}〜{MONITOR_END}）"}
    base["camera_ok"] = True
    if not enabled:
        return {**base, "monitor": False, "reason": "off", "label": "在席判定はオフ"}
    return {**base, "monitor": True, "reason": "work", "label": "監視中"}


# ---------- 以前の記録（logs/presence。読むだけ） ----------
def _day_path(day: str) -> Path:
    return PRESENCE_DIR / f"{day}.json"


def load_day(day: str) -> dict:
    """以前の形の在席の記録 {"minutes": {"HH:MM": "P"|"A"}, "completed": {...}}（無ければ空）。判定には使わない"""
    p = _day_path(day)
    data = {"minutes": {}, "completed": {}}
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data["minutes"] = dict(loaded.get("minutes") or {})
                data["completed"] = dict(loaded.get("completed") or {})
        except (OSError, ValueError):
            logger.exception("以前の在席の記録 %s を読めません。空の記録として扱います", p)
    return data


def day_data(db: Session, day: str) -> dict:
    """その日の分ごとの状態 {"minutes": {"HH:MM": "P"|"A"|"D"|"N"|"L"|"X"}, "legacy": bool}（X＝勉強ではない）。
    DB（presence_minutes）に記録があればそれ（L＝写真の疑いの P）、無ければ以前のファイル（表示だけ）"""
    rows = presence.day_rows(db, day)
    if rows:
        return {"minutes": {m: ("L" if r.state == "P" and not r.liveness_ok else r.state) for m, r in rows.items()},
                "legacy": False}
    return {"minutes": dict(load_day(day)["minutes"]), "legacy": True}


def _minutes_between(start: str, end: str) -> list[str]:
    """start〜end（end は含まない）の "HH:MM" 一覧。日またぎ対応（長さは policy.span_minutes。不正なら空）"""
    s, span = policy.parse_hm(start), policy.span_minutes(start, end)
    if s is None or span is None:
        return []
    return [policy.minutes_to_hm(m) for m in range(s, s + span)]


def _count(data: dict) -> dict:
    vals = list(data["minutes"].values())
    return {k: vals.count(k) for k in ("P", "A", "D", "N", "L", "X")}


def window_stats(data: dict, start: str, end: str) -> dict:
    """時間帯の在席統計。監視対象外の分（記録なし）は分母に入れない。D・N・L・X は在席にしない"""
    mins = _minutes_between(start, end)
    present = sum(1 for m in mins if data["minutes"].get(m) == "P")
    absent = sum(1 for m in mins if data["minutes"].get(m) in ("A", "D", "N", "L", "X"))
    total = len(mins)
    monitored = present + absent
    rate = round(present / monitored * 100) if monitored else None
    return {"total_min": total, "monitored_min": monitored, "present_min": present,
            "absent_min": absent, "rate": rate}


# ---------- 画面用のまとめ ----------
def blocks_from_minutes(data: dict) -> list[dict]:
    """分の並びを「同じ状態が続く区間」にまとめる（タイムライン表示用）"""
    out = []
    cur = None
    for hm in sorted(data["minutes"]):
        st = data["minutes"][hm]
        idx = policy.parse_hm(hm)
        if idx is None:
            continue
        if cur and cur["status"] == st and cur["end_idx"] == idx:
            cur["end_idx"] = idx + 1
        else:
            if cur:
                out.append(cur)
            cur = {"status": st, "start_idx": idx, "end_idx": idx + 1}
    if cur:
        out.append(cur)
    return [{"status": b["status"], "start": policy.minutes_to_hm(b["start_idx"]),
             "end": policy.minutes_to_hm(b["end_idx"]),
             "minutes": b["end_idx"] - b["start_idx"]} for b in out]


def _rate(c: dict) -> int | None:
    mon = c["P"] + c["A"] + c["D"] + c["N"] + c["L"] + c["X"]
    return round(c["P"] / mon * 100) if mon else None


def day_summary(db: Session, day: str) -> dict:
    data = day_data(db, day)
    s = crud.get_all_settings(db)
    c = _count(data)
    monitored = sum(c.values())
    todo = quota.todo_today(db) if day == clock.today_str() else None
    rows = {h["id"]: h for h in (todo or {}).get("habits", [])}
    habits = []
    for it in quota.habits_for_date(db, day):
        if not it.start or not it.end:
            continue
        opt = habit_options.habit_option(s, it, day)
        r = rows.get(it.id) or {}
        habits.append({
            "title": it.title, "start": it.start, "end": it.end,
            "off_camera": opt["off_camera"], "min_minutes": opt["min_minutes"],
            "record_only": bool(opt.get("record_only")), "camera_off": bool(opt.get("camera_off")),
            "timer_only": bool(opt.get("timer_only")),
            "done": bool(r.get("done")), "done_at": r.get("at", ""),
            "need_minutes": r.get("need_minutes"), "counted_minutes": r.get("done_minutes", 0),
            "measured_minutes": r.get("measured_minutes", 0),
            **window_stats(data, it.start, it.end),
        })
    return {
        "date": day, "enabled": presence.enabled_on(s, day), "gating": presence.gating_on(s, day),
        "mode": presence.mode_info(s, day)["mode"], "legacy": data["legacy"],
        "monitored_min": monitored, "present_min": c["P"], "absent_min": c["A"],
        "dark_min": c["D"], "unavailable_min": c["N"], "photo_min": c["L"], "not_study_min": c["X"],
        "rate": _rate(c),
        "blocks": blocks_from_minutes(data),
        "classes": class_blocks(db, day),
        "camera_off_windows": camera_off_windows(db, day),
        "habits": habits,
        "study": {"counted": crud.study_minutes(db, day), "measured": crud.study_measured_minutes(db, day)},
    }


def week_summary(db: Session, end_day: str) -> list[dict]:
    end = datetime.strptime(end_day, "%Y-%m-%d").date()
    out = []
    for i in range(6, -1, -1):
        d = (end - timedelta(days=i)).isoformat()
        c = _count(day_data(db, d))
        out.append({"date": d, "label": clock.WEEKDAY_JA[(end - timedelta(days=i)).weekday()],
                    "monitored_min": sum(c.values()), "present_min": c["P"], "rate": _rate(c)})
    return out


# ---------- API：ワーカーとのやり取り ----------
class Sample(BaseModel):
    ts: float                                  # 撮った時刻（UNIX 秒。同じ PC の時計）
    score: float = Field(0.0, ge=0, le=1.0)    # いちばん確からしい顔の確からしさ（顔が無ければ 0）
    faces: int = Field(0, ge=0, le=50)
    brightness: float | None = Field(None, ge=0, le=255)
    cx: float | None = None                    # 顔の中心（判定用の幅 policy.PRESENCE_DETECT_WIDTH の画像の上の px）
    cy: float | None = None
    idle_sec: float | None = Field(None, ge=0)   # キーボード・マウスの操作が無かった秒数
    detector: str = ""                         # yunet / haar


class PingBody(BaseModel):
    samples: list[Sample] = Field(default_factory=list, max_length=120)


class CameraResultBody(BaseModel):
    ok: bool
    brightness: float | None = None
    faces: int = 0
    width: int = 0
    height: int = 0
    backend: str = ""
    error: str = ""
    index: int = 0              # 確認に使ったカメラ番号
    found: list[dict] = []      # 見つかったカメラ（index 0〜4 のうち開けたもの：{index, width, height, backend}）
    detector: str = ""
    score: float | None = None


def _camera_note(r: dict | None, dark: float) -> str:
    if not r:
        return ""
    found = r.get("found") or []
    if not r.get("ok"):
        if found:
            nums = "・".join(str(f.get("index")) for f in found)
            return (f"カメラ番号 {r.get('index', 0)} を開けません。見つかったカメラは番号 {nums} です。"
                    "下の「使うカメラ」で選び直してください")
        return "カメラを開けません。他のアプリが使用中か、Windows の設定 › プライバシー › カメラ で「デスクトップ アプリにカメラへのアクセスを許可」がオフになっていないか確認してください"
    b = r.get("brightness")
    if b is not None and b < dark:
        return ("映像が真っ暗です。カメラにカバー（プライバシーシャッター）が掛かっている可能性があります。"
                "カバーを外しても暗いときは、別のカメラ番号（下の「使うカメラ」）か、仮想カメラ（NVIDIA Broadcast 等）が選ばれていないかを確認してください")
    if r.get("faces", 0) == 0:
        return "カメラは映っていますが顔が検出されていません。「カメラの映り方を確かめる」で顔が枠に入っているか確認してください"
    return "カメラ・顔検出とも正常です"


def _camera_state(dark: float) -> dict:
    """画面に出すカメラの状態。last は「カメラを確認」の結果（無ければ、確認中でないときだけ最後のサンプル）"""
    with _state_lock:
        cam = dict(_cam)
    pending = (clock.timestamp() - cam["test_requested"]) < 90 if cam["test_requested"] else False
    last = cam["result"] if cam["result"] is not None else (None if pending else cam["ping"])
    return {"test_pending": pending, "last": last, "ping": cam["ping"], "note": _camera_note(last, dark)}


def _preview_active(now_ts: float | None = None) -> bool:
    now_ts = clock.timestamp() if now_ts is None else now_ts
    with _state_lock:
        return now_ts < _preview["until"]


@router.get("/api/presence/config")
def get_config(db: Session = Depends(get_db)):
    """ワーカー（約20秒ごと）と画面が読む。monitor が False のときワーカーはカメラを開かない"""
    cfg = habit_options.presence_config(db)
    st = monitor_state(db)
    presence.note_monitor(monitor_state(db, with_calibration=False) if st.get("reason") == "calibration" else st)
    now_ts = clock.timestamp()
    return {**cfg, "monitor": st["monitor"], "reason": st["reason"], "label": st["label"],
            "camera_ok": st["camera_ok"], "in_hours": st["in_hours"],
            "camera": _camera_state(cfg["thresholds"]["dark"]),
            "camera_off_windows": camera_off_windows(db, clock.today_str()),
            "status": presence.status_now(db, now_ts),
            "preview": _preview_active(now_ts), "calibrating": _calibrating(now_ts),
            "sample_sec": policy.PRESENCE_SAMPLE_SEC, "detect_width": policy.PRESENCE_DETECT_WIDTH,
            "rules": {"ratio": policy.PRESENCE_RATIO, "allowed_absence_min": policy.PRESENCE_ALLOWED_ABSENCE_MIN,
                      "min_samples_per_min": policy.PRESENCE_MIN_SAMPLES_PER_MIN,
                      "liveness_window_min": policy.LIVENESS_WINDOW_MIN},
            "now": clock.hm(),
            "window": {"start": MONITOR_START, "end": MONITOR_END}}


class ConfigBody(BaseModel):
    presence_enabled: bool | None = None
    camera_index: int | None = Field(None, ge=0, le=habit_options.CAMERA_INDEX_MAX)


@router.post("/api/presence/config")
def set_config(body: ConfigBody, request: Request, db: Session = Depends(get_db)):
    """在席判定・カメラの設定。在席判定をオフにする変更は、制限中は断り（423）、翌日から有効（当日の抜け道にしない）"""
    _require_local(request)
    if body.presence_enabled is not None:
        value, looser = presence.enabled_change(crud.get_all_settings(db), bool(body.presence_enabled))
        if looser:
            quota.deny_if_locked(db, "在席判定をオフにすること")
        crud.set_setting(db, presence.KEY_ENABLED, value)
    if body.camera_index is not None:
        crud.set_setting(db, "camera_index", int(body.camera_index))
    db.commit()
    return get_config(db)


class ThresholdBody(BaseModel):
    score: float | None = Field(None, ge=policy.PRESENCE_SCORE_RANGE[0], le=policy.PRESENCE_SCORE_RANGE[1])
    dark: float | None = Field(None, ge=policy.PRESENCE_DARK_RANGE[0], le=policy.PRESENCE_DARK_RANGE[1])


@router.post("/api/presence/thresholds")
def set_thresholds(body: ThresholdBody, request: Request, db: Session = Depends(get_db)):
    """顔の確からしさ・暗さの基準（調整の案を当てはめる）。下げる（甘くする）変更は制限中は 423・翌日から有効"""
    _require_local(request)
    new, looser = presence.thresholds_change(crud.get_all_settings(db), body.score, body.dark)
    if looser:
        quota.deny_if_locked(db, "在席判定の基準を甘くすること")
    crud.set_setting(db, presence.KEY_THRESHOLDS, new)
    db.commit()
    return {"thresholds": presence.thresholds(crud.get_all_settings(db)), "pending": looser}


@router.post("/api/presence/camera_test")
def camera_test(request: Request):
    """画面の「カメラを確認」：ワーカーに1回だけ撮って報告させる（結果は /api/presence/config の camera.last）"""
    _require_local(request)
    with _state_lock:
        _cam.update({"test_requested": clock.timestamp(), "result": None})
    return {"ok": True, "note": "ワーカーが次の確認（最長20秒）でカメラを開き、結果を報告します"}


@router.post("/api/presence/camera_result")
def camera_result(body: CameraResultBody, request: Request, db: Session = Depends(get_db)):
    """ワーカーからのカメラ確認の結果（合言葉つき）"""
    _require_worker(request)
    result = {**body.model_dump(), "at": clock.now().strftime("%H:%M:%S")}
    with _state_lock:
        _cam.update({"result": result, "test_requested": 0.0})
    dark = presence.thresholds(crud.get_all_settings(db))["dark"]
    return {"ok": True, "note": _camera_note(result, dark)}


@router.post("/api/presence/ping")
def ping(body: PingBody, request: Request, db: Session = Depends(get_db)):
    """ワーカーからの在席のサンプル（約2秒ごとに撮ったものを約10秒ごとにまとめて。合言葉つき・PC の中からだけ）。
    監視対象の時間だけ1分ごとに数える（services/presence.record_samples）"""
    _require_worker(request)
    now = clock.now()
    now_ts = now.timestamp()
    samples = [x.model_dump() for x in body.samples]
    if samples:
        last = max(samples, key=lambda x: x["ts"])
        with _state_lock:
            _cam["ping"] = {"ok": True, "brightness": last["brightness"], "faces": int(last["faces"]),
                            "score": last["score"], "detector": last["detector"],
                            "width": 0, "height": 0, "backend": "", "error": "",
                            "at": now.strftime("%H:%M:%S")}
    if _calibrating(now_ts):
        _calibration_collect(samples, now_ts)
    st = monitor_state(db, now, with_calibration=False)
    if not st["monitor"]:
        return {"ok": True, "recorded": False, "reason": st["reason"]}
    res = presence.record_samples(db, samples, now_ts)
    db.commit()
    return {"ok": True, "recorded": True, **res}


@router.get("/api/presence/day")
def get_day(date: schemas.OptDateStr = "", db: Session = Depends(get_db)):
    return day_summary(db, date or clock.today_str())


@router.get("/api/presence/week")
def get_week(date: schemas.OptDateStr = "", db: Session = Depends(get_db)):
    day = date or clock.today_str()
    return {"end": day, "days": week_summary(db, day)}


@router.get("/api/presence/status")
def get_status(db: Session = Depends(get_db)):
    """在席の確かめのいまの様子（アプリの注意書き用。services/presence.status_now）"""
    return presence.status_now(db)


# ---------- 習慣ごとの設定 ----------
class HabitOptionBody(BaseModel):
    title: str
    off_camera: bool = False
    min_minutes: int = 0
    record_only: bool = False   # 記録だけ（解放条件に入れない。F23）
    camera_off: bool = False    # この時間帯はカメラを開かない（AI面接の練習など）。完了はタイマーだけで数える


@router.get("/api/presence/habit_options")
def list_habit_options(db: Session = Depends(get_db)):
    """習慣ごとの画角外・最低時間の設定（有効値と、翌日から有効になる予定の値）"""
    s = crud.get_all_settings(db)
    today = clock.today_str()
    out = []
    for it in quota.habit_items(db):
        opt = habit_options.habit_option(s, it, today)
        out.append({"title": it.title, "start": it.start, "end": it.end,
                    "window_minutes": quota.habit_duration_minutes(it), **opt})
    return out


@router.put("/api/presence/habit_options")
def put_habit_option(body: HabitOptionBody, request: Request, db: Session = Depends(get_db)):
    """習慣ごとの設定。タイマーだけで数える方向の変更（画角外・カメラ停止・記録だけにする・最低時間を短くする）は
    制限中は 423、そうでなければ翌日から有効（2026-11-10 依頼者の決定）"""
    _require_local(request)
    item = next((it for it in quota.habit_items(db) if it.title == body.title.strip()), None)
    if item is None:
        raise HTTPException(status_code=404, detail="その習慣が見つかりません")
    window = quota.habit_duration_minutes(item)
    args = (body.off_camera, body.min_minutes, window)
    kw = {"record_only": body.record_only, "camera_off": body.camera_off}
    if habit_options.is_weaker_option(db, item, *args, **kw):
        quota.deny_if_locked(db, "習慣をタイマーだけで数える設定（画角外・カメラ停止・記録のみ・最低時間を短く）にすること")
    res = habit_options.set_habit_option(db, item, *args, **kw)
    db.commit()
    return {"title": item.title, **res}


# ---------- 📷 カメラの映り方を確かめる（preview） ----------
def framing_hint(face: dict | None) -> str:
    """顔の枠（画像に対する割合 x, y, w, h）→ 映り方の助言（問題なければ空）"""
    if not face:
        return ""
    x, y, w, h = (float(face.get(k) or 0) for k in ("x", "y", "w", "h"))
    if y <= 0.02:
        return "顔の上が切れています。カメラを少し下に向けるか、顔が枠の中に入るよう位置を直してください"
    if y + h >= 0.98:
        return "顔の下が切れています。カメラを少し上に向けてください"
    if w < 0.10:
        return "顔が小さく映っています。カメラに近づくか、カメラを近くに置いてください"
    g = PREVIEW_GUIDE
    cx, cy = x + w / 2, y + h / 2
    if not (g["x"] <= cx <= g["x"] + g["w"] and g["y"] <= cy <= g["y"] + g["h"]):
        return "顔が点線の枠から外れています。座る位置かカメラの向きを直すと、離れたときとの区別がはっきりします"
    return ""


def preview_status(meta: dict | None, frame_at: float, started: float, now_ts: float, th: dict) -> dict:
    """映り方の確認の判定 {code, label, hint}（画面の1行）"""
    if meta is None or now_ts - frame_at > PREVIEW_STALE_SEC:
        if now_ts - started < PREVIEW_STALE_SEC + 4:
            return {"code": "starting", "label": "カメラを準備しています…", "hint": ""}
        return {"code": "unavailable", "label": "カメラが使えません",
                "hint": (meta or {}).get("error") or "カメラの接続・他のアプリの使用・Windows のカメラの許可を確認してください"}
    if meta.get("error"):
        return {"code": "unavailable", "label": "カメラが使えません", "hint": str(meta["error"])}
    b = meta.get("brightness")
    if b is not None and b < th["dark"]:
        return {"code": "dark", "label": "暗すぎます（カバーを確認）",
                "hint": "カメラのカバー（プライバシーシャッター）を開けてください。部屋が暗いときは明かりをつけてください"}
    faces = [f for f in meta.get("faces") or [] if float(f.get("score") or 0) >= th["score"]]
    if faces:
        best = max(faces, key=lambda f: float(f.get("score") or 0))
        return {"code": "ok", "label": "在席と判定できています", "hint": framing_hint(best)}
    weak = meta.get("faces") or []
    hint = ("顔らしいものは見えていますが、確からしさが基準に届きません。顔全体が映るようにしてください"
            if weak else "顔全体（おでこからあごまで）が点線の枠に入るよう、カメラの向きを直してください")
    return {"code": "no_face", "label": "顔が見つかりません", "hint": hint}


def _preview_view(db: Session) -> dict:
    now_ts = clock.timestamp()
    th = presence.thresholds(crud.get_all_settings(db))
    with _state_lock:
        p = {k: v for k, v in _preview.items() if k != "frame"}
        has_frame = _preview["frame"] is not None
    active = now_ts < p["until"]
    meta = p["meta"] or {}
    today = clock.today_str()
    data = day_data(db, today)
    recent = [{"minute": m, "state": data["minutes"][m]} for m in sorted(data["minutes"])][-30:]
    return {"active": active, "remaining_sec": max(0, int(p["until"] - now_ts)) if active else 0,
            "seq": p["seq"], "has_frame": has_frame and active,
            "width": meta.get("width"), "height": meta.get("height"),
            "faces": meta.get("faces") or [], "brightness": meta.get("brightness"),
            "detector": meta.get("detector") or "",
            "status": preview_status(p["meta"] if has_frame else None, p["at"], p["started"], now_ts, th)
            if active else {"code": "stopped", "label": "止まっています", "hint": ""},
            "guide": dict(PREVIEW_GUIDE), "thresholds": th,
            "today": {"counts": _count(data), "recent": recent}}


@router.post("/api/presence/preview/start")
def preview_start(request: Request, db: Session = Depends(get_db)):
    """映り方の確認を始める（PREVIEW_SEC 秒で自動で止まる。もう一度押すと延長）。授業・面接の前後・特例中は 409"""
    _require_local(request)
    st = monitor_state(db, with_calibration=False)
    if st["reason"] in NO_CAMERA_REASONS:
        raise HTTPException(status_code=409, detail=f"いまはカメラを開けません（{st['label']}）")
    now_ts = clock.timestamp()
    with _state_lock:
        if now_ts >= _preview["until"]:
            _preview.update({"started": now_ts, "frame": None, "meta": None, "at": 0.0})
        _preview["until"] = now_ts + PREVIEW_SEC
    return Response(content=json.dumps(_preview_view(db), ensure_ascii=False), media_type="application/json",
                    headers=NO_STORE)


@router.post("/api/presence/preview/stop")
def preview_stop(request: Request):
    """映り方の確認をやめる（画像はメモリから消す）"""
    _require_local(request)
    with _state_lock:
        _preview.update({"until": 0.0, "frame": None, "meta": None, "at": 0.0})
    return {"ok": True}


@router.get("/api/presence/preview/wanted")
def preview_wanted(request: Request):
    """ワーカーが約1秒ごとに見に来る：いま映り方の確認の画像を送るか（合言葉つき）"""
    _require_worker(request)
    return {"active": _preview_active()}


class PreviewFrameBody(BaseModel):
    jpeg_b64: str = Field("", max_length=PREVIEW_MAX_BYTES * 4 // 3 + 8)
    width: int = 0
    height: int = 0
    faces: list[dict] = Field(default_factory=list, max_length=20)   # {x, y, w, h, score}（画像に対する割合）
    brightness: float | None = None
    detector: str = ""
    error: str = ""


@router.post("/api/presence/preview/frame")
def preview_frame(body: PreviewFrameBody, request: Request):
    """ワーカーからの映り方の確認の画像（合言葉つき）。確認中でなければ受け取らない（409）。メモリにだけ置く"""
    _require_worker(request)
    now_ts = clock.timestamp()
    frame = None
    if body.jpeg_b64:
        try:
            frame = base64.b64decode(body.jpeg_b64, validate=True)
        except ValueError:
            raise HTTPException(status_code=422, detail="画像を読めません")
        if len(frame) > PREVIEW_MAX_BYTES or not frame.startswith(b"\xff\xd8"):
            raise HTTPException(status_code=422, detail="画像の形が違います")
    faces = []
    for f in body.faces:
        try:
            faces.append({k: round(float(f.get(k) or 0), 4) for k in ("x", "y", "w", "h", "score")})
        except (TypeError, ValueError):
            continue
    with _state_lock:
        if now_ts >= _preview["until"]:
            _preview.update({"frame": None, "meta": None})
            raise HTTPException(status_code=409, detail="映り方の確認は止まっています")
        _preview.update({"frame": frame, "at": now_ts, "seq": _preview["seq"] + 1,
                         "meta": {"width": body.width, "height": body.height, "faces": faces,
                                  "brightness": body.brightness, "detector": body.detector,
                                  "error": body.error}})
    return {"ok": True}


@router.get("/api/presence/preview/state")
def preview_state(request: Request, db: Session = Depends(get_db)):
    """画面が約3回/秒読む：映り方の確認の様子（顔の枠・明るさ・判定・今日の分ごとの結果）"""
    _require_local(request)
    return Response(content=json.dumps(_preview_view(db), ensure_ascii=False), media_type="application/json",
                    headers=NO_STORE)


@router.get("/api/presence/preview/frame.jpg")
def preview_image(request: Request):
    """いまのカメラの画像（確認中だけ。保存しない・キャッシュさせない・PC の中からだけ）"""
    _require_local(request)
    with _state_lock:
        frame = _preview["frame"] if clock.timestamp() < _preview["until"] else None
    if frame is None:
        raise HTTPException(status_code=404, detail="画像がありません")
    return Response(content=frame, media_type="image/jpeg", headers=NO_STORE)


# ---------- 調整（10分の案内つき） ----------
def _calibration_collect(samples: list[dict], now_ts: float) -> None:
    with _state_lock:
        started = _calib["started"]
        if not started:
            return
        for s in samples:
            ph = presence.calibration_phase(float(s["ts"]) - started)
            if ph is None or float(s["ts"]) < started:
                continue
            _calib["samples"].append({"phase": ph["name"], "score": round(float(s.get("score") or 0), 3),
                                      "brightness": s.get("brightness")})


def _calibration_view(db: Session) -> dict:
    now_ts = clock.timestamp()
    with _state_lock:
        started = _calib["started"]
        samples = list(_calib["samples"])
    active = _calibrating(now_ts)
    elapsed = now_ts - started if started else 0
    phase = presence.calibration_phase(elapsed) if active else None
    saved = crud.get_setting(db, presence.KEY_CALIBRATION) or None
    current = None
    if started:
        counts = {}
        for s in samples:
            counts[s["phase"]] = counts.get(s["phase"], 0) + 1
        current = {"started": datetime.fromtimestamp(started).strftime("%H:%M:%S"), "counts": counts,
                   "finished": phase is None}
        if phase is None:
            current["suggestion"] = presence.suggest_thresholds(samples)
    return {"active": active and phase is not None, "phase": phase,
            "phases": [{"name": p[0], "minutes": p[1], "guide": p[2]} for p in presence.CALIBRATION_PHASES],
            "total_min": presence.CALIBRATION_TOTAL_MIN, "current": current,
            "saved": ({k: v for k, v in saved.items() if k != "samples"} if isinstance(saved, dict) else None),
            "thresholds": presence.thresholds(crud.get_all_settings(db)),
            "mode": presence.mode_info(crud.get_all_settings(db))}


@router.post("/api/presence/calibration/start")
def calibration_start(request: Request, db: Session = Depends(get_db)):
    """調整を始める（10分。画面の案内に合わせて動く）。授業・面接の前後・特例中は 409"""
    _require_local(request)
    st = monitor_state(db, with_calibration=False)
    if st["reason"] in NO_CAMERA_REASONS:
        raise HTTPException(status_code=409, detail=f"いまはカメラを開けません（{st['label']}）")
    with _state_lock:
        _calib.update({"started": clock.timestamp(), "samples": []})
    return _calibration_view(db)


@router.post("/api/presence/calibration/stop")
def calibration_stop(request: Request, db: Session = Depends(get_db)):
    """調整をやめる（集めたサンプルは捨てる）"""
    _require_local(request)
    with _state_lock:
        _calib.update({"started": 0.0, "samples": []})
    return _calibration_view(db)


@router.post("/api/presence/calibration/finish")
def calibration_finish(request: Request, db: Session = Depends(get_db)):
    """調整を終えて、結果（確からしさ・明るさだけ）と基準の案を保存する。基準を当てはめるのは本人（/api/presence/thresholds）"""
    _require_local(request)
    now_ts = clock.timestamp()
    with _state_lock:
        started = _calib["started"]
        samples = list(_calib["samples"])
    if not started or presence.calibration_phase(now_ts - started) is not None:
        raise HTTPException(status_code=409, detail="調整はまだ終わっていません")
    sug = presence.suggest_thresholds(samples)
    at = clock.now_str()
    settings = crud.get_all_settings(db)
    crud.set_setting(db, presence.KEY_CALIBRATION, {"at": at, "suggestion": sug, "samples": samples})
    # 調整を終えた翌日から本番（すでに本番ならそのまま。2026-11-10 依頼者の決定）
    crud.set_setting(db, presence.KEY_ENFORCE, presence.enforce_after_calibration(settings, at=at))
    db.commit()
    with _state_lock:
        _calib.update({"started": 0.0, "samples": []})
    return {**_calibration_view(db), "result": sug}


@router.get("/api/presence/calibration")
def calibration_state(db: Session = Depends(get_db)):
    return _calibration_view(db)


@router.post("/api/presence/enforce/stop")
def enforce_stop(request: Request, db: Session = Depends(get_db)):
    """試運転に戻す（本番の取りやめ・本番になる予定の取り消し）。数える分が増える＝弱める変更なので、
    制限中は断り（423）、翌日から有効。本番に戻すのは調整をもう一度終えたとき（翌日から）"""
    _require_local(request)
    value, looser = presence.enforce_stop_change(crud.get_all_settings(db))
    if value is not None:
        if looser:
            quota.deny_if_locked(db, "在席判定を試運転に戻すこと")
        crud.set_setting(db, presence.KEY_ENFORCE, value)
        db.commit()
    return get_config(db)
