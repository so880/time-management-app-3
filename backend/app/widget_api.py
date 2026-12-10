"""小窓（quick_widget.py）とのやり取りの API：生存確認・計測状態・アプリからの開始／停止の指示。

小窓は20秒ごとに ping を送ってくる。60秒来なければ「閉じられた」とみなし、
ホームに「🪟 小窓を表示」ボタンが現れる → 押すとここから pythonw で起動する。
アプリ → 小窓への指示（「この習慣でタイマー開始」「止めて記録」）は90秒で失効し、
小窓は GET /api/widget/command を1秒ごとに見に来る（以前は ping の返事でも渡していたが、渡り道を1つにした。2026-11-08）。
指示には番号（id）を付け、小窓が「その番号を受け取った」と返す（?ack=番号）まで同じ指示を渡し続ける
（2026-11-09：問い合わせの返事が時間切れで小窓に届かないと、本体では消えたのに小窓は動き続け、
アプリの「終了して記録」が効かないことがあった）。小窓は同じ番号の指示を1回だけ実行する。
ack を送らない古い小窓には、従来どおり1回だけ渡して消す。

状態はメモリだけ（WidgetState。複数の要求が同時に来ても壊れないようにロックで守る）。
計測の時間そのものの確認は widget_sessions（DB に保存）、記録は sessions.record_session。
"""
import logging
import subprocess
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from . import clock, config, crud, focus_api, gcal_sync, schemas, sessions, widget_sessions
from . import widget_state as widget_store   # 小窓の状態（同じ名前の API widget_state と分ける）
from .database import SessionLocal, get_db
from .services import activity, autotimer, calibration_cue, counting, fatigue, gate, presence, quota

router = APIRouter()
logger = logging.getLogger(__name__)

WIDGET_SCRIPT = config.DESKTOP_DIR / "quick_widget.py"
# 小窓の状態と指示は widget_state.py（focus_api も読む）。ここでも同じ名前で使えるようにする
WidgetState = widget_store.WidgetState
WIDGET_COMMAND_TTL = widget_store.WIDGET_COMMAND_TTL
widget = widget_store.widget


STOPPED_BY_SHOW_SEC = gcal_sync.STOP_RESULT_KEEP_SECONDS   # 本体が止めた知らせをスマホのページに見せる長さ（止めた結果と同じ）


def last_stop_view() -> dict | None:
    """本体が手のタイマーを止めた最後の知らせ（widget_state.last_stop）に、その記録の「計測 ○分のうち数えた ○分」
    （sessions の最近の記録。同じ項目で、止めた時刻の近くに書いたもの）を付けたもの。無ければ None"""
    last = widget_store.last_stop()
    if not last:
        return None
    for rec in reversed(sessions.records_after(0)):
        if rec["content"] == last["task"] and abs(float(rec["end_ts"]) - last["cut_at"]) <= 120:
            last["counted"] = rec["counted"]
            break
    return last


# ---------- スマホ用ページとのつなぎ（main がスマホの確認のループ gcal_sync.phone_poll_loop に渡す） ----------
def pc_timer_state() -> dict:
    """PC 側で動いている計測（小窓 or アプリの集中モード）。スマホ用ページに見せるため gcal_sync.phone_sync_once に渡す。
    計測していないときも、awaiting（小窓で止めたあと「何をやった？」を選ぶまで記録されない）と
    auto_pending（PC で答えるまで数えない自動の計測の数）を付ける（スマホのページに出す。答えるのは PC の中からだけ）"""
    now = clock.timestamp()
    extra = {"awaiting": bool(widget.alive(now) and widget.awaiting and not widget.running),
             "auto_pending": autotimer.pending_count()}
    stopped_by = last_stop_view()
    if stopped_by and now - stopped_by["noted_at"] <= STOPPED_BY_SHOW_SEC:
        extra["stopped_by"] = stopped_by   # 本体が止めた（席を離れた等）：スマホのページにも出す
    if widget.stopping(now):
        return {"running": False, **extra}   # 止める指示を出した（スマホにも止まったと見せる）
    if widget.measuring(now):
        return {"running": True, "task": (autotimer.TASK_LABEL if widget.auto_id else widget.task) or "（タスク未選択）",
                "started": int((widget.started() or now) * 1000), "source": "widget", "auto": bool(widget.auto_id),
                **extra}
    try:
        with SessionLocal() as db:
            st = crud.focus_view(db)
            task = st.get("current_task")
            if st.get("page") == "active" and task and st.get("start_time"):
                return {"running": True, "task": task.get("タスク") or "",
                        "started": int(float(st["start_time"]) * 1000), "source": "app", **extra}
    except Exception:
        logger.exception("集中モードの状態を読めません（スマホには「計測なし」と見せます）")
    return {"running": False, **extra}


def pc_timer_stop() -> str:
    """スマホからの「PC の計測を止めて記録」。小窓なら指示を出して止める（/api/widget/command）、
    アプリの集中モードなら記録して終了。
    本体がもう止める指示を出している（席を離れた・ゲーム等）ときは、その指示を置き換えない
    （置き換えると、離れた時刻までの記録が「いままで」の記録になる。記録は1回だけ。2026-12-01 統合）"""
    if widget.stopping():
        return "widget"
    if widget.measuring():
        widget.set_command(stop=True)
        return "widget"
    return "app" if _finish_focus("📱 スマホから終了") else ""


def _finish_focus(note: str, cut_at: float | None = None, reason: str = "") -> bool:
    """アプリの集中モードを、ここまでの分を記録して終える（スマホからの停止・ゲームを開いたとき・席を離れたとき）。
    cut_at（本体が決めた区切り。席を離れた時刻）があれば、そこまでの分だけを記録する。終えたら True"""
    with SessionLocal() as db:
        row = crud.get_or_create_state(db)
        task = crud.state_to_dict(row, db).get("current_task")
        if row.page != "active" or not task:
            return False
        now = clock.now()
        end_ts = now.timestamp()
        if cut_at is not None:
            end_ts = min(end_ts, max(float(row.start_time or end_ts), float(cut_at)))
        rec = sessions.record_session(db, category=task["カテゴリ"], content=task["タスク"],
                                      minutes=focus_api.elapsed_minutes(row, end_ts), end_ts=end_ts,
                                      note=note, now=now, sheet_task_id=str(task.get("sheet_task_id") or ""))
        sessions.note_last_record(task["タスク"], end_ts, counting.summary(db, rec.intervals, rec.minutes, rec.credited),
                                  source="app")
        if reason:
            widget_store.note_stop(reason, task["タスク"], task["カテゴリ"], end_ts, "app")
        crud.update_state(db, {"pending_review": None, "current_task": None, "start_time": None,
                               "page": "dashboard"})
        gate.publish_gate(db, now)
        db.commit()
        sessions.bump_record_rev()   # アプリの画面に「記録が増えた」と知らせる（widget/status の rev）
        return True


# ---------- ⏱ 自動のタイマー（services/autotimer。2026-11-19 依頼者の決定） ----------
def _timer_view(db: Session, now_ts: float) -> autotimer.TimerView:
    """小窓・アプリの集中モード・iPhone のタイマーの今の様子（自動のタイマーの判断に渡す）"""
    st = crud.focus_view(db)
    focus = None
    if st.get("page") == "active" and st.get("current_task") and st.get("start_time"):
        focus = float(st["start_time"])
    alive = widget.alive(now_ts)
    task = st.get("current_task") or {}
    return autotimer.TimerView(
        task=widget.task if (alive and widget.running and not widget.auto_id) else "",
        focus_task=str(task.get("タスク") or "") if focus else "",
        alive=alive, supports_auto=widget.supports_auto, running=alive and widget.running,
        auto_id=widget.auto_id if widget.running else "", awaiting=alive and widget.awaiting,
        started_at=widget.started(), last_ping=widget.last_ping or widget.closed_at, stopped_at=widget.stopped_at,
        focus_started_at=focus, phone_running=bool(gcal_sync.phone_timer_state().get("running")))


def _focus_task(db: Session) -> str:
    """アプリの集中モードで計測中の項目の名前（計測していなければ空）"""
    st = crud.focus_view(db)
    task = st.get("current_task") or {}
    if st.get("page") == "active" and task and st.get("start_time"):
        return str(task.get("タスク") or "計測")
    return ""


def _refuse_during_focus(db: Session) -> bool:
    """集中モード中に小窓の手のタイマーが動いている：止める指示を出す。同じ時間を2つの計測で二重に数えないため
    （2026-12-01）。区切りは「集中モードを始めた時刻」と「小窓を始めた時刻」の遅いほう：
    小窓の ▶ で集中モードの後に始めたなら何も記録しない、小窓が先に始まっていた（本体の再起動の直後などで、
    本体が小窓を見ていない間に集中モードを始めた）なら、集中モードを始めた時刻までの小窓の分は記録する。
    止める指示を出したら True（このあとの区間には入れない）"""
    if not (widget.running and not widget.auto_id):
        return False
    st = crud.focus_view(db)
    cur = st.get("current_task") or {}
    if not (st.get("page") == "active" and cur and st.get("start_time")):
        return False
    focus = str(cur.get("タスク") or "計測")
    if not widget.stopping():
        cut = max(float(widget.started() or 0.0), float(st["start_time"]))
        widget.set_command(stop=True, record_reason=f"アプリの集中モードで「{focus}」を計測中だった", cut_at=cut)
    return True


def autotimer_tick(now_ts: float | None = None) -> list[dict]:
    """自動のタイマーの判断を1回する（main が約5秒ごとに呼ぶ）。始める・止めるは小窓への指示（/api/widget/command）で伝える。
    手のタイマーをゲームで止めるときは、止めた理由と区切りの時刻（cut_at）を付ける：小窓は尋ねずに、
    cut_at までの分を手で止めたときと同じ道（POST /api/logs）で記録する"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    try:
        with SessionLocal() as db:
            acts = autotimer.tick(db, _timer_view(db, now_ts), now_ts)
            db.commit()
    except Exception:
        autotimer.forget_saved()   # 保存できなかった：次に DB から読み直す
        raise
    for a in acts:
        if a["do"] == "start":
            widget.set_command(start=autotimer.TASK_LABEL, auto={"id": a["id"], "started_at": a["started_at"]})
        elif a["do"] == "stop_auto":
            widget.set_command(stop=True, auto_stop=a["id"], auto_note=a.get("note", ""))
        elif a["do"] == "stop_manual":
            label = autotimer.REASONS.get(a["reason"], a["reason"])
            logger.info("%sので、小窓のタイマーを止めます（区切りまでの分を尋ねずに記録します）", label)
            widget.set_command(stop=True, record_reason=label, cut_at=a.get("cut_at"), resume=bool(a.get("resume")))
            if a.get("cut_at") is not None:
                widget_store.note_stop(label, widget.task, "勉強", a["cut_at"], "widget")
        elif a["do"] == "stop_focus":
            label = autotimer.REASONS.get(a["reason"], a["reason"])
            logger.info("%sので、アプリの集中モードを終えます（区切りまでの分は記録します）", label)
            if a["reason"] == "away":
                _finish_focus("🚶 席を離れたため終了", cut_at=a.get("cut_at"), reason=label)
            else:
                _finish_focus("🎮 ゲームを開いたため終了")
    return acts


# ---------- API ----------
def _auto_complete_while_running(task: str, observed_sec: int) -> None:
    """習慣を計測中で、今日の記録の合計＋この計測の分が規定時間（時間帯の長さ）に達したら、止める前でも自動で完了にする。
    この計測の分は「小窓の経過時間」「本体が確かめた時間」「今日の 0時以降」のいちばん短いもの
    （23:30 に始めた計測で今日の習慣を前日分込みで完了にしない・経過時間の偽装を数えない）。
    ふつうの習慣は、そのうちカメラで席にいた分だけを数える（services/presence。2026-11-10）"""
    now = clock.now()
    since_midnight = int((now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds())
    sec = min(widget.elapsed_sec, observed_sec, since_midnight)
    minutes = sec // 60
    if minutes <= 0:
        return
    with SessionLocal() as db:
        now_ts = now.timestamp()
        credited = presence.credited_minutes_for(db, now_ts - sec, now_ts, minutes, clock.today_str(now))
        # この計測はまだ記録になっていないので pending として足す（今日の記録の合計は quota が数える）
        if quota.auto_complete_habit_by_study(db, task, minutes, now, pending_credited=credited):
            gate.publish_gate(db, now)
            db.commit()


@router.post("/api/widget/ping")
def widget_ping(body: schemas.WidgetPing | None = None):
    """小窓からの生存通知。計測中なら task / elapsed_sec も届く（アプリのリアルタイム表示用）。
    返事は {"ok": true, "presence_warn": 注意, "presence_mode": 段階} （アプリからの指示は /api/widget/command で渡す）。
    presence_warn：計測中で、カメラで席にいた分として数えられていないとき（カメラが使えない・暗い・授業中など）の
    短い注意（services/presence.status_now。小窓が「記録中」の代わりに出す）。数えているとき・試運転中は空。
    presence_mode：在席判定の段階 off／trial（試運転）／on（本番）。trial のときは試運転が終わる日
    presence_from（YYYY-MM-DD。決まっていなければ空）も返す。小窓は「記録中」の横に出す。
    live：計測中の「計測 ○分／数えた ○分」と、いま数えているか・何分前から数えていないか（services/counting.live_view。
    計測していなければ欄が無い）。presence_warn はその short（判定の出そろった分が続けて数えられていない長さで出す）"""
    body = body or schemas.WidgetPing()   # 中身のない ping も受け付ける
    widget.update(body, clock.timestamp())
    activity.note_timer(widget.running, widget.started())   # 勉強ではない状態の判定は、タイマーの間だけ
    # 自動の計測（services/autotimer）は本体が区間を決めて保留にするので、手のタイマーの区間（widget_sessions）には入れない
    refused = False
    if widget.running and not widget.auto_id:
        try:
            with SessionLocal() as db:
                refused = _refuse_during_focus(db)
        except Exception:
            logger.exception("集中モードの状態を読めません")
    if widget.running and not widget.auto_id and not refused:
        # 本体の時計で「ping が続いていた区間」を記録する（記録の分数を確かめるため：widget_sessions）
        observed = 0
        try:
            with SessionLocal() as db:
                widget_sessions.observe(db, widget.task, started_at=widget.started_at)
                observed = widget_sessions.observed_seconds(db)   # 余裕の秒数は足さない（確かめた時間だけ）
                db.commit()
        except Exception:
            logger.exception("小窓の計測区間の記録に失敗しました")   # 取り消された分はメモリにも残らない（widget_sessions）
        if widget.task:
            try:
                _auto_complete_while_running(widget.task, observed)
            except Exception:
                logger.exception("計測中の習慣の自動完了に失敗しました（次の ping でやり直します）")
    warn, mode, since, live = "", "", "", None
    if widget.running:
        try:
            with SessionLocal() as db:
                live = _live(db, clock.timestamp())
                # 注意は「判定の出そろった分」が続けて数えられていない長さで出す（最後の1サンプルで点滅させない。2026-12-01）
                warn, mode = (live or {}).get("short", ""), (live or {}).get("mode", "")
                if mode == "trial":
                    since = presence.mode_info(crud.get_all_settings(db)).get("trial_until", "")
        except Exception:
            logger.exception("在席の確かめの様子を読めません（小窓には注意を出しません）")
    out = {"ok": True, "presence_warn": warn, "presence_mode": mode, "presence_from": since}
    if live:
        out["live"] = live
    return out


# PC の計測の状態（pc_timer_state / pc_timer_stop）を渡すので、gcal_sync ではなくここに置く
# （gcal_sync が widget_api を読まないように。パスは以前と同じ）
@router.post("/api/gcal/import_phone")
def gcal_import_phone(db: Session = Depends(get_db)):
    """今すぐiPhone記録を取り込む（Apps Script の phone_sync を1回呼ぶ）"""
    gcal_sync.ensure_gcal_defaults(db)
    r = gcal_sync.phone_sync_once(db, pc_timer_state, pc_timer_stop)
    return {"ok": True, "added": r["added"], "timer": r["timer"]}


@router.post("/api/widget/state")
def widget_state(body: schemas.WidgetPing):
    """小窓の開始・終了・記録の直後に、状態をすぐ知らせる受け口。
    20秒ごとの ping（計測の確認・習慣の自動完了）を待たずに、アプリの表示が約1秒で変わる。
    古い状態（sent_at が前より小さい）は使わない。
    計測の確認（widget_sessions）には本体の時計で受け取った時刻を使う（小窓が送る時刻は使わない）：
    開始の知らせは区間の始まり、終了の知らせ（計測中→止まった）は区間の終わり。
    ちょうど25分で止めた計測が、最後の ping（20秒ごと）までの24分台で切り捨てられないように"""
    now = clock.timestamp()
    was_running = widget.running   # 終了の区間の終わりは observe_stop が「最後の ping から GAP_SEC 以内」で確かめる
    was_auto = bool(widget.auto_id)
    applied = widget.update(body, now)
    activity.note_timer(widget.running, widget.started(), now)
    # 自動の計測は手のタイマーの区間（widget_sessions）に入れない（始まり・終わりとも）
    manual = (body.running and not widget.auto_id) or (not body.running and was_running and not was_auto)
    if applied and manual and body.running:
        try:
            with SessionLocal() as db:
                if _refuse_during_focus(db):
                    manual = False   # 集中モード中に始めた小窓：区間に入れない（記録せずに止める）
        except Exception:
            logger.exception("集中モードの状態を読めません")
    if applied and manual:
        try:
            with SessionLocal() as db:
                if body.running:
                    widget_sessions.observe(db, widget.task, now, started_at=widget.started_at)
                else:
                    widget_sessions.observe_stop(db, now)
                db.commit()
        except Exception:
            logger.exception("小窓の計測区間の記録に失敗しました（次の知らせ・ping でやり直します）")
    return {"ok": True, "applied": applied}


# ---------- 計測中の「数える分」（services/counting。2026-12-01） ----------
def _live_intervals(db: Session, now_ts: float) -> tuple[str, list[tuple[float, float]]]:
    """いま動いている計測の区間 (出どころ, [(始め, 終わり)])。計測していなければ ("", [])。
    小窓の手のタイマーは本体が確かめた区間（記録のときと同じ widget_sessions）、自動のタイマー・アプリの集中モード・
    iPhone のタイマーは始めた時刻からいままで（それぞれの記録と同じ区間の取り方）"""
    if widget.shown_running(now_ts):
        if widget.auto_id:
            st = widget.started()
            return "widget", ([(st, now_ts)] if st else [])
        return "widget", widget_sessions.observed_intervals(db, now_ts)
    st = crud.focus_view(db)
    if st.get("page") == "active" and st.get("current_task") and st.get("start_time"):
        start = max(float(st["start_time"]), now_ts - sessions.MAX_LOG_MINUTES * 60)
        return "app", [(start, now_ts)]
    ph = gcal_sync.phone_timer_state()
    if ph.get("running") and ph.get("started_at"):
        start = max(float(ph["started_at"]), now_ts - sessions.MAX_LOG_MINUTES * 60)
        return "phone", [(start, now_ts)]
    return "", []


def _live(db: Session, now_ts: float) -> dict | None:
    """計測中の様子（services/counting.live_view ＋ 出どころ・自動の計測か）。計測していなければ None"""
    source, intervals = _live_intervals(db, now_ts)
    if not source:
        return None
    out = counting.live_view(db, intervals, now_ts)
    out.update({"running": True, "source": source, "auto": bool(source == "widget" and widget.auto_id)})
    return out


@router.get("/api/timer/live")
def timer_live(db: Session = Depends(get_db)):
    """計測中の「計測 ○分／数えた ○分」と、いま数えているか・何分前から数えていないか・理由（services/counting.live_view）。
    アプリ（ホーム・集中モード・習慣の全画面ロック）が計測中に約15秒ごとに読む。計測していなければ {"running": false}。
    auto（自動のタイマー）は答えるまで何にも数えない（数える分は「答えたら数える分」の目安）。
    読むだけ（写真の疑いの途中の判定を書いても commit しない）"""
    live = _live(db, clock.timestamp())
    db.rollback()
    return live or {"running": False}


# ---------- 😮‍💨 疲れた（2026-12-03 依頼者の決定 5。記録だけ・タイマーは止めない） ----------
@router.post("/api/fatigue")
def fatigue_mark(db: Session = Depends(get_db)):
    """計測中に「疲れた」を押した：いま計測している項目・始めてからの分・その時点の数えた分を本体が調べて残す。
    小窓の計測を先に見て、無ければアプリの集中モード。計測していなければ 409。押しまちがいは DELETE /api/fatigue/{id}"""
    now = clock.timestamp()
    if widget.measuring(now) and not widget.stopping(now):
        task = autotimer.TASK_LABEL if widget.auto_id else widget.task
        source, category, started = "widget", "勉強", widget.started()
        sheet_id = "" if widget.auto_id else widget_store.peek_sheet_pick(widget.task)
    else:
        st = crud.focus_view(db)
        cur = st.get("current_task") or {}
        if not (st.get("page") == "active" and cur and st.get("start_time")):
            raise HTTPException(status_code=409, detail="計測していません（「疲れた」は計測中に押します）")
        task, source, category = str(cur.get("タスク") or ""), "app", str(cur.get("カテゴリ") or "")
        started, sheet_id = float(st["start_time"]), str(cur.get("sheet_task_id") or "")
    credited = None
    try:
        live = _live(db, now)
        credited = int(live["credited_min"]) if live and live.get("credited_min") is not None else None
    except Exception:
        logger.exception("「疲れた」の時点の数えた分を読めません（記録は残します）")
    db.rollback()   # 計測の様子を読んだだけ（写真の疑いの途中の判定などを書かない）
    row = fatigue.add(db, ts=now, source=source, task=task, category=category, sheet_task_id=sheet_id,
                      started_ts=started, credited_min=credited)
    db.commit()
    return {"ok": True, **fatigue.mark_dict(row), "undo_sec": fatigue.UNDO_SEC}


@router.get("/api/widget/command")
def widget_command(ack: int | None = None):
    """小窓が1秒ごとに見に来る、アプリ・スマホからの指示 {id, start?: タスク名, stop?: true}。
    DB には触れない軽い受け口。ack（小窓が受け取った最後の番号）が来るまで同じ指示を渡す（WidgetState.take_command）。
    勉強ではない状態の判定のお知らせ（services/activity.widget_notice）があれば activity に付ける：
    記録だけ＝「合っていましたか」を聞く、本番＝全画面の表示。本番のときは stop の指示で1回だけ止める
    （手のタイマーは尋ねずに、止めた時刻までの分を記録する。判定した分は X なので数える分には入らない）"""
    notice = activity.widget_notice()
    if notice and _auto_notice(notice["id"]):
        notice = None   # 自動の計測の間の判定：全画面・質問は出さない（自動のタイマーが静かに止めて確認する）
    if notice and notice["block"] and widget.measuring() and activity.claim_stop(notice["id"]):
        widget.set_command(stop=True, record_reason=f"勉強ではない状態（{notice['kind_label']}）と判定した")
    out = widget.take_command(ack=ack)
    if notice:
        out["activity"] = notice
    r = autotimer.rev()
    if r:
        out["auto_rev"] = r   # 自動の計測の保留が変わった合図（小窓は /api/autotimer/pending を読み直す）
    cal = calibration_cue.cue(clock.timestamp())
    if cal:
        out["calibration"] = cal   # 在席の調整の合図（調整の間と終わった直後だけ。小窓は札と短い音で知らせる）
    return out


def _auto_notice(notice_id: str) -> bool:
    """勉強ではない状態の判定のお知らせが、自動の計測の間のものか（番号は "YYYY-MM-DD HH:MM"）"""
    try:
        ts = datetime.strptime(str(notice_id), "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        return False
    return autotimer.covers(ts)


@router.post("/api/widget/start")
def widget_start(body: schemas.WidgetStart | None = None, db: Session = Depends(get_db)):
    """アプリから小窓のタイマーを開始させる（習慣の全画面ロックの「小窓で開始」）。
    小窓が閉じていれば起動する。指示は小窓が起動後に /api/widget/command で受け取る（90秒で失効）"""
    task = (body.task if body else "").strip()
    if not task:
        raise HTTPException(status_code=422, detail="task を指定してください")
    if widget.measuring() and not widget.auto_id:
        raise HTTPException(status_code=409, detail=f"小窓は「{widget.task}」を計測中です")
    focus = _focus_task(db)
    if focus:   # 同じ時間を二重に数えない（2026-12-01）
        raise HTTPException(status_code=409, detail=f"アプリの集中モードで「{focus}」を計測中です。"
                                                    "集中モードを終えてから小窓で始めてください")
    widget_store.forget_stop()
    # シートの行の ▶ から始めた：記録が届いたらこのやることに結び付ける（2026-12-03）
    widget_store.remember_sheet_pick(task, (body.sheet_task_id if body else "").strip())
    # 自動の計測の間なら、それを止めて（保留にして）手のタイマーに切り替える
    widget.set_command(start=task, replace_auto=bool(widget.measuring() and widget.auto_id))
    launched = widget_show()
    return {"ok": True, "task": task, "launched": not launched.get("already")}


@router.post("/api/widget/stop")
def widget_stop():
    """アプリから小窓のタイマーを止めて記録させる（画角外の習慣「終了」ボタン用。F22）。
    小窓は1秒ごとの問い合わせ（/api/widget/command）で stop を受け取り、通常の終了と同じ記録処理を行う"""
    if not widget.measuring():
        raise HTTPException(status_code=409, detail="小窓は計測していません")
    widget.set_command(stop=True)
    return {"ok": True, "task": widget.task}


@router.post("/api/widget/bye")
def widget_bye():
    widget.reset()
    widget.closed_at = clock.timestamp()   # 自動の計測はここで終わる（autotimer は閉じた時刻までを区間にする）
    activity.note_timer(False, None)
    return {"ok": True}


@router.get("/api/widget/status")
def widget_status():
    """alive に加えて、計測中なら started_at（始めた時刻・UNIX 秒）と「今この瞬間の経過秒」を返す。
    経過秒は floor(今 − started_at)。アプリは started_at から自分で数えると小窓と同じ秒で進む"""
    now = clock.timestamp()
    alive = widget.alive(now)
    # 止める指示を出した直後は「止まった」と見せる（小窓が指示を受け取って知らせるまでの間も、経過が進まないように）
    running = widget.shown_running(now)
    out = {
        "alive": alive,
        "running": running,
        "stopping": widget.stopping(now) and alive,
        # 止めたあと、小窓で「何をやったか」を選んでいる途中（アプリは「小窓で記録を選んでください」と出す）
        "awaiting": alive and not running and widget.awaiting,
        "task": (autotimer.TASK_LABEL if widget.auto_id else widget.task) if running else "",
        "elapsed_sec": widget.elapsed(now) if running else 0,
        "started_at": widget.started() if running else None,
        "source": "widget" if running else "",
        "auto": bool(running and widget.auto_id),   # 自動のタイマーが計測中（答えるまで何にも数えない）
        # 記録が増えるたびに変わる番号（小窓・スマホから止めて記録したとき、アプリが今日の勉強・習慣を読み直す合図）
        "rev": sessions.record_rev(),
        # 開始の指示が小窓に届かないまま期限で失効した（{task, at}。画面は「始まりませんでした」と出す）
        "start_failed": widget.start_failed(now),
    }
    # 本体が手のタイマーを止めた（席を離れた等）：理由・時刻と、記録できていれば「計測 ○分・数えたのは ○分」。
    # アプリは「続きから始める」を出す（新しい計測を始めたら消える）
    last = last_stop_view()
    if last and not running:
        out["last_stop"] = last
    # 小窓が動いていなければ、iPhone のタイマー（Apps Script 経由・約30秒ごと更新）を表示に使う
    if not running:
        ph = gcal_sync.phone_timer_state()
        if ph["running"]:
            out.update({"running": True, "task": "📱 " + ph["task"],
                        "elapsed_sec": ph["elapsed_sec"], "started_at": ph.get("started_at"),
                        "source": "phone"})
    return out


def _widget_process_running() -> bool:
    """小窓のプロセスがこの PC で動いているか（appctl の判定。ping が途切れていても動いていることがある：
    PC の復帰直後・本体の再起動直後。2026-12-01：2つ目の小窓を起動していた）"""
    try:
        ctl = config.appctl()
        return bool(ctl.running(ctl.WIDGET))
    except Exception:
        logger.exception("小窓のプロセスを確かめられません（動いていない扱いで起動します）")
        return False


@router.post("/api/widget/show")
def widget_show():
    if widget.alive() or _widget_process_running():
        return {"ok": True, "already": True}
    if not WIDGET_SCRIPT.exists():
        raise HTTPException(status_code=404, detail="quick_widget.py が見つかりません")
    # Python の選び方は launcher と同じ（appctl.widget_python：venv に PySide6 があれば venv、無ければ PATH の pythonw）
    subprocess.Popen([config.appctl().widget_python(), str(WIDGET_SCRIPT)], cwd=str(config.ROOT_DIR))
    return {"ok": True, "already": False}
