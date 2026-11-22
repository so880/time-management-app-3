"""スマホ・iPad（Tailscale 経由）のホームの API と、その接続の設定（2026-11-08。docs/PHONE.md）。

- GET  /api/remote/info     … 自分が遠く（スマホ）か・接続の設定（PC の中にだけ、許可したアカウントなどを返す）
- PUT  /api/remote/config   … 接続の設定（PC の中からだけ。オンにする・名前やアカウントを変えるのは制限中は不可。オフはいつでも）
- GET  /api/remote/summary  … スマホのホームに出すもの（今日の予定・急ぎのやること・解除まであと何件・起床／就寝）
- POST /api/remote/start    … 小窓のタイマーを始める（解放の条件に入る習慣は断る：PC の前で始める決まりのため）
- POST /api/remote/wake / sleep … 起きた・寝た時刻（settings の sleep_log。新しい表は作らない）

遠くから使える操作の一覧と、接続の見分け・許可は remote_access。
"""
import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import clock, config, crud, life_assignments, life_events, life_schedule, remote_access, schemas, widget_api
from .database import get_db
from .services import gate, google_events, habit_options, quota

router = APIRouter()
logger = logging.getLogger(__name__)

SLEEP_LOG_KEY = "sleep_log"          # {日付: {"wake": "HH:MM", "sleep": "HH:MM"}}（その日の朝に起きた・その日の夜に寝た）
SLEEP_LOG_DAYS = 120                 # 残す日数
SLEEP_DAY_CUTOFF_HOUR = 5            # この時刻より前の「寝た」は前の日の夜として記録する（0:30 に寝た → 前の日の夜）
QUICK_TASKS_KEY = "remote_quick_tasks"
DEFAULT_QUICK_TASKS = ["ジム"]       # すぐ始める決まったもの（BACKLOG G「ジムなど」）
DUE_SOON_DAYS = 3                    # 「急ぎ」に出す期限（今日から何日後まで。期限切れも出す）
HOST_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.ts\.net$")


# ---------- 設定 ----------
class RemoteConfigBody(BaseModel):
    enabled: bool = False
    host: str = ""            # PC の Tailscale の名前（例 desktop-abc.tail1234.ts.net）
    allowed_login: str = ""   # 使ってよい Tailscale のアカウント（例 someone@gmail.com）


def _deny_remote(request: Request) -> None:
    if remote_access.request_is_remote(request):
        raise HTTPException(status_code=403, detail="スマホからはこの設定を変えられません（PC で操作してください）")


@router.get("/api/remote/info")
def remote_info(request: Request, detect: bool = False, db: Session = Depends(get_db)):
    """detect=true（設定の画面）のときだけ、この PC の Tailscale の名前・アカウントを tailscale status で調べる
    （アプリを開くたびに呼ぶ画面の選び分けでは調べない）"""
    if remote_access.request_is_remote(request):
        # ここまで来た＝ remote_guard を通った（本人のアカウント）
        return {"remote": True, "login": request.headers.get(remote_access.LOGIN_HEADER, "")}
    cfg = remote_access.config_from_settings({k: crud.get_setting(db, k) for k in remote_access.REMOTE_SETTING_KEYS})
    st = gate.gate_state(db)
    ctl = config.appctl()
    installed = bool(ctl.tailscale_exe()) if detect else False
    found = ctl.tailscale_self() if installed else {"host": "", "login": ""}
    return {"remote": False, "enabled": cfg["enabled"], "host": cfg["host"], "allowed_login": cfg["login"],
            "url": f"https://{cfg['host']}/" if cfg["host"] else "",
            "can_change": bool(st.get("tasks_done") and st.get("game_base")),
            # この PC の Tailscale（入っていれば。画面の入力欄の候補に出す）
            "tailscale": {"checked": bool(detect), "installed": installed, "host": found["host"], "login": found["login"]}}


@router.put("/api/remote/config")
def set_config(body: RemoteConfigBody, request: Request, db: Session = Depends(get_db)):
    """スマホからの接続の設定。オフにするのはいつでも。オンにする・名前・アカウントを変えるのは、
    制限中（ノルマ・勉強目標が未達成、またはゲームの時間帯の外）は 423（ほかの制限の設定と同じ決まり）"""
    _deny_remote(request)
    host = remote_access.normalize_host(body.host)
    login = remote_access.normalize_login(body.allowed_login)
    if host and not HOST_RE.match(host):
        raise HTTPException(status_code=422, detail="PC の名前は「〜.ts.net」の形で入力してください（tailscale status で確認できます）")
    if body.enabled and (not host or not login):
        raise HTTPException(status_code=422, detail="オンにするには PC の名前と、使う Tailscale のアカウントの両方が必要です")
    cur = remote_access.config_from_settings({k: crud.get_setting(db, k) for k in remote_access.REMOTE_SETTING_KEYS})
    new = {"enabled": bool(body.enabled), "host": host, "login": login}
    only_off = (not new["enabled"]) and new["host"] == cur["host"] and new["login"] == cur["login"]
    if new != cur and not only_off:
        st = gate.gate_state(db)
        if not (st.get("tasks_done") and st.get("game_base")):
            raise HTTPException(status_code=423, detail="制限中はスマホからの接続をオンにしたり、名前・アカウントを変えたりできません"
                                "（オフにするのはいつでもできます）。今日のノルマと勉強目標を達成してから設定してください")
    crud.set_setting(db, remote_access.KEY_ENABLED, new["enabled"])
    crud.set_setting(db, remote_access.KEY_HOST, host)
    crud.set_setting(db, remote_access.KEY_LOGIN, login)
    db.commit()
    remote_access.forget_config()
    return remote_info(request, False, db)


# ---------- スマホのホーム ----------
def _schedule_today(db: Session, day: str) -> list[dict]:
    """今日の予定（時間割・単発の予定・Google の予定）を時刻順に。習慣は「急ぎ」の側に出すのでここには入れない"""
    out = []
    for b in life_schedule.blocks_for(db, day):
        if not b.get("cancelled") and b.get("enabled", True):
            out.append({"start": b["start"], "end": b["end"], "title": b["title"], "kind": "時間割",
                        "note": b.get("room") or ""})
    for e in life_events.list_events(day, db):
        out.append({"start": e["start"], "end": e["end"], "title": e["title"], "kind": "予定",
                    "note": e.get("note") or "", "done": e.get("done", False)})
    for g in google_events.google_events_for(db, day):
        out.append({"start": "" if g["allday"] else g["start"], "end": "" if g["allday"] else g["end"],
                    "title": g["title"], "kind": "Google", "note": g.get("location") or "", "allday": g["allday"]})
    out.sort(key=lambda x: (x["start"] != "", x["start"]))   # 終日 → 時刻順
    return out


def _due_soon(db: Session, day: str) -> list[dict]:
    end = clock.shift_day(day, DUE_SOON_DAYS)
    out = []
    for a in life_assignments.due_items(db, "", end):
        out.append({"title": a.title, "due": a.due_date, "due_time": a.due_time or "",
                    "days_left": clock.days_until(a.due_date), "focus": bool(a.focus), "category": a.category or ""})
    return out


def _gate_habit_titles(db: Session, day: str) -> set[str]:
    """解放の条件に入る今日の習慣の名前（記録だけの習慣は除く。quota.gate_habit_titles）"""
    return quota.gate_habit_titles(db, day)


def _quick_tasks(db: Session, day: str) -> list[str]:
    raw = crud.get_setting(db, QUICK_TASKS_KEY)
    names = [str(x).strip() for x in (raw if isinstance(raw, list) else DEFAULT_QUICK_TASKS) if str(x).strip()]
    settings = crud.get_all_settings(db)
    names += [it.title for it in quota.habits_for_date(db, day) if habit_options.is_record_only(settings, it, day)]
    blocked = _gate_habit_titles(db, day)
    out = []
    for n in names:
        if n not in out and n not in blocked:
            out.append(n)
    return out


def _sleep_view(db: Session, day: str) -> dict:
    log = crud.get_setting(db, SLEEP_LOG_KEY) or {}
    if not isinstance(log, dict):
        log = {}
    today = log.get(day) or {}
    last_night = log.get(clock.shift_day(day, -1)) or {}
    return {"wake": today.get("wake", ""), "sleep": today.get("sleep", ""), "last_sleep": last_night.get("sleep", "")}


@router.get("/api/remote/summary")
def remote_summary(db: Session = Depends(get_db)):
    """スマホのホームに出すものをまとめて返す（読むだけ）"""
    now = clock.now()
    day = clock.today_str(now)
    st = gate.gate_state(db, now)
    return {
        "date": day, "now": clock.hm(now),
        "gate": {"tasks_done": st["tasks_done"], "site_unlocked": st["site_unlocked"],
                 "game_unlocked": st["game_unlocked"], "remaining": st["remaining"],
                 "study_minutes": st["study_minutes"], "target_value": st["target_value"]},
        "must": [{"title": m["title"], "done": bool(m["checked"])} for m in st["required"]],
        "habits": [{"title": h["title"], "start": h["start"] or "", "end": h["end"] or "", "done": h["done"],
                    "level": h["level"], "record_only": h["record_only"], "need_minutes": h["need_minutes"],
                    "done_minutes": h.get("done_minutes", 0)} for h in st["habits"]],
        "due": _due_soon(db, day),
        "schedule": _schedule_today(db, day),
        "sleep": _sleep_view(db, day),
        "quick": _quick_tasks(db, day),
    }


# ---------- タイマー ----------
@router.post("/api/remote/start")
def remote_start(body: schemas.WidgetStart, db: Session = Depends(get_db)):
    """スマホから PC の小窓のタイマーを始める。
    解放の条件に入る今日の習慣は断る（423）：習慣の完了は「PC の前でタイマーを動かした時間」で決める決まり。
    スマホから始められると、PC から離れたまま習慣を完了にできてしまう（制限を弱める）ため"""
    task = (body.task or "").strip()
    if not task:
        raise HTTPException(status_code=422, detail="task を指定してください")
    if quota.strip_phone_prefix(task) in _gate_habit_titles(db, clock.today_str()):
        raise HTTPException(status_code=423, detail=f"「{task}」は習慣なので、PC の前で始めてください（スマホからは始められません）")
    return widget_api.widget_start(schemas.WidgetStart(task=task))


# ---------- 起床・就寝 ----------
class SleepBody(BaseModel):
    time: schemas.OptHHMM = ""   # 空なら今の時刻


def sleep_day(kind: str, day: str, hm: str) -> str:
    """記録する日付：寝た時刻が SLEEP_DAY_CUTOFF_HOUR 時より前なら前の日の夜"""
    if kind == "sleep" and int(hm[:2]) < SLEEP_DAY_CUTOFF_HOUR:
        return clock.shift_day(day, -1)
    return day


def _record_sleep(db: Session, kind: str, body: SleepBody | None) -> dict:
    now = clock.now()
    hm = (body.time if body else "") or clock.hm(now)
    day = sleep_day(kind, clock.today_str(now), hm)
    log = crud.get_setting(db, SLEEP_LOG_KEY) or {}
    if not isinstance(log, dict):
        log = {}
    entry = dict(log.get(day) or {})
    entry[kind] = hm
    log[day] = entry
    keep = sorted(log)[-SLEEP_LOG_DAYS:]
    crud.set_setting(db, SLEEP_LOG_KEY, {d: log[d] for d in keep})
    db.commit()
    return {"ok": True, "date": day, kind: hm}


@router.post("/api/remote/wake")
def record_wake(body: SleepBody | None = None, db: Session = Depends(get_db)):
    """起きた時刻（同じ日にもう一度押したら上書き）"""
    return _record_sleep(db, "wake", body)


@router.post("/api/remote/sleep")
def record_sleep(body: SleepBody | None = None, db: Session = Depends(get_db)):
    """寝た時刻（同じ夜にもう一度押したら上書き。5時より前は前の日の夜）"""
    return _record_sleep(db, "sleep", body)
