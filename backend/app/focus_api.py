"""今日の状態・履歴・ルーレット・集中モード・ふりかえりの API（アプリの「勉強」の流れ）。

- 「いまゲームができるか」は gate.gate_state の game_unlocked だけを使う（ここで組み立て直さない）
- 計測した時間の記録は sessions.record_session だけで書く（日付またぎの分割・習慣の自動完了を含む）
- GET は読むだけ（日付が変わった後の「今日の初期値」も crud.state_view がその場で当てはめる）。
  書く API は最後に1回だけ commit する
"""
import random

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from . import clock, crud, life_assignments, logic, models, schemas, sessions, widget_sessions, widget_state
from .config import SOS_LIST
from .database import get_db
from .services import counting, gate, quota, roulette_sheet, sheet_view

router = APIRouter()

MIN_STUDY_TARGET = 30   # 今日の勉強目標の下限（分）。ホームの入力欄と同じ
MAX_LOG_MINUTES = sessions.MAX_LOG_MINUTES   # 1件の記録の上限（分）
LOG_END_AT_MAX_AGE_SEC = 7 * 24 * 3600   # 送り直しで受け付ける「終わった時刻」の古さの上限（7日）


def elapsed_minutes(row: models.DailyState, now_ts: float | None = None) -> int:
    """集中モードの経過分。規定時間を過ぎても「終了を押すまで」の実時間を数える。
    消し忘れ対策として MAX_LOG_MINUTES（8時間）で頭打ち"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    start = row.start_time or now_ts
    return max(0, min(int((now_ts - start) / 60), MAX_LOG_MINUTES))


def can_game(db: Session) -> bool:
    """いまゲームができるか（解放判定 gate.gate_state の結果。ルーレットにゲームを入れるかに使う）"""
    return bool(gate.gate_state(db)["game_unlocked"])


def _current_task(db: Session) -> tuple[models.DailyState, dict]:
    """実行中のタスク。無ければ 409"""
    row = crud.get_or_create_state(db)
    task = crud.state_to_dict(row, db).get("current_task")
    if not task:
        raise HTTPException(status_code=409, detail="実行中のタスクがありません")
    return row, task


# ---------- 今日の状態 ----------
@router.get("/api/state")
def read_state(db: Session = Depends(get_db)):
    """今日の状態（日付またぎのリセットはその場で当てはめる。読むだけ）"""
    return crud.state_view(db)


@router.patch("/api/state")
def patch_state(changes: schemas.StatePatch, db: Session = Depends(get_db)):
    """状態の部分更新（画面から変えてよいのは ページ と 今日の勉強目標の確定 だけ。それ以外の項目は 422。2026-11-06）。

    勉強時間（study_time_total）・実行中のタスクなどは本体の処理だけが書く。
    目標は1日1回だけ確定でき（target_locked）、確定後は変えられない（ゲームの解放条件になるため）"""
    row = crud.get_or_create_state(db)
    allowed = {}
    if changes.page is not None:
        allowed["page"] = changes.page
    if changes.target_value is not None:
        v = changes.target_value
        if row.target_locked and v != row.target_value:
            raise HTTPException(status_code=423, detail="今日の勉強目標はすでに確定しています（変更は明日から）")
        if v < MIN_STUDY_TARGET:
            raise HTTPException(status_code=422, detail=f"勉強目標は {MIN_STUDY_TARGET} 分以上にしてください")
        allowed["target_value"] = v
    if changes.target_locked is not None:
        if not changes.target_locked and row.target_locked:
            raise HTTPException(status_code=423, detail="確定した目標は取り消せません")
        allowed["target_locked"] = bool(changes.target_locked) or bool(row.target_locked)
    row = crud.update_state(db, allowed)
    gate.publish_gate(db)   # 目標が変わると勉強目標の判定が変わる
    db.commit()
    return crud.state_to_dict(row, db)


# ---------- 履歴 ----------
@router.get("/api/logs")
def read_logs(db: Session = Depends(get_db)):
    return crud.get_logs(db)


@router.post("/api/logs")
def create_log(body: schemas.LogBody, db: Session = Depends(get_db)):
    """履歴の追加（クイックスタート小窓の連携入口でもある）。
    今日の勉強・気分転換の合計は記録から数える（crud.study_minutes）ので、ここで足し込む必要はない。
    """
    # 1件の分数は 0〜MAX_LOG_MINUTES に収める（大きな値を送って勉強目標・習慣を一気に満たす抜け道を防ぐ）
    minutes = sessions.clamp_minutes(body.minutes)
    # 終わった時刻：送り直し（pending）は「やった時刻」で記録する。未来や古すぎる時刻は受け付けない
    now_ts = clock.timestamp()
    end_ts = now_ts
    if body.end_at is not None:
        if not (now_ts - LOG_END_AT_MAX_AGE_SEC <= body.end_at <= now_ts + 60):
            raise HTTPException(status_code=422, detail="end_at（終わった時刻）が範囲外です")
        end_ts = min(float(body.end_at), now_ts)
    try:
        # 本体が ping で確かめられた計測時間までしか記録しない（curl などで分数だけ送る抜け道を防ぐ。widget_sessions）
        note = body.note
        allowed, intervals = widget_sessions.claim(db, end_ts)
        # 数える分（席にいた分）は終わった時刻までの区間で調べる（本体が自動で止めた計測は、止めた理由の後の時間を入れない）
        intervals = [(a, min(b, end_ts)) for a, b in intervals if a < end_ts]
        if minutes > allowed:
            note = (note + f"（届いた{minutes}分のうち、本体が計測を確認できた{allowed}分を記録）").strip()
            minutes = allowed
        if minutes <= 0:
            db.commit()   # 区間を「使用済み」にしたことは保存する
            # reason：short＝1分未満の計測（本体の不調ではない）／unverified＝本体が計測を確かめられなかった
            # （小窓と本体のつながりが切れていた等）。小窓はこれで文を変える（2026-12-01）
            return {"ok": True, "habit_level": "", "recorded_minutes": 0,
                    "reason": "short" if intervals else "unverified"}
        # シートのやること：小窓が選んだ ID（widget_pick）か、アプリのシートの行の ▶ で始めたときに覚えた ID
        sheet_id, via = (body.sheet_task_id, "widget_pick") if body.sheet_task_id else \
            widget_state.take_sheet_pick(body.content)
        rec = sessions.record_session(db, category=body.category, content=body.content, minutes=minutes,
                                      end_ts=end_ts, note=note, bgm=body.bgm, intervals=intervals,
                                      details=body.model_dump(include=set(sessions.DETAIL_KEYS)),
                                      sheet_task_id=sheet_id, started_via=via)
        # 計測 ○分のうち数えた ○分と、数えなかった内訳（小窓が記録したあとの文に使う。services/counting）
        counted = counting.summary(db, rec.intervals, rec.minutes, rec.credited)
        gate.publish_gate(db)  # 解放判定を更新（勉強目標は数える分＝席にいた分で変わる）
        db.commit()
        sessions.note_last_record(body.content, end_ts, counted, source="widget")
        sessions.bump_record_rev()   # 画面に「記録が増えた」と知らせる（widget/status の rev）
    except Exception:
        db.rollback()   # 「使用済み」の写しも捨てる（メモリの記録は commit された内容のまま。widget_sessions）
        raise
    return {"ok": True, "habit_level": rec.habit_level, "recorded_minutes": minutes,
            "credited_minutes": rec.credited, "counted": counted}


# ---------- ゲーム解放 ----------
@router.get("/api/game/status")
def game_status(db: Session = Depends(get_db)):
    """ゲーム解放状態（画面表示用。判定は gate.gate_state の結果をそのまま使う）"""
    st = gate.gate_state(db)
    return {
        "unlocked": st["game_unlocked"],
        "study_ok": st["goal_met"],        # 勉強時間 ≥ 今日の目標（時間帯は含めない。時間帯は is_unlock_time）
        "tasks_done": st["tasks_done"],    # 必須タスク＋今日の習慣の条件
        "study_time_total": st["study_minutes"],          # 数える分（タイマーの分のうちカメラで席にいた分）
        "study_measured_total": st.get("study_measured_minutes", st["study_minutes"]),   # タイマーで計測した分
        "target_value": st["target_value"],
        "is_unlock_time": st["game_window_open"],
        "window": st["game_window"],       # 07:00〜21:00 固定（変更不可）
    }


# ---------- ルーレット ----------
def _live_task(db: Session) -> tuple[set[str], set[str]]:
    """いま計測している項目の名前とシートの ID（小窓・集中モード）。ルーレットに出さない（2026-12-07 決定 4）。
    見方は sheet_sync.measuring_ids と同じ（小窓は止めている途中・自動のタイマーを除く／集中モードは start_time のある active。
    状態の行を1回読むだけの crud.focus_view を使う）"""
    names: set[str] = set()
    ids: set[str] = set()
    w = widget_state.widget
    now = clock.timestamp()
    if w.measuring(now) and not w.stopping(now) and not w.auto_id and w.task:
        names.add(w.task.removeprefix("📱 ").strip())
        sid = widget_state.peek_sheet_pick(w.task)
        if sid:
            ids.add(sid)
    st = crud.focus_view(db)
    cur = st.get("current_task") or {}
    if st.get("page") == "active" and cur and st.get("start_time"):
        names.add(str(cur.get("タスク") or "").strip())
        if cur.get("sheet_task_id"):
            ids.add(str(cur["sheet_task_id"]))
    names.discard("")
    return names, ids


def _roulette_inputs(db: Session) -> dict:
    """抽選に渡す候補（今日の必須の未完了・ルーレット項目・シートの行。決まりは logic.roulette_candidates）"""
    names, ids = _live_task(db)
    return {"must": quota.must_unfinished_titles(db),                  # 未完了の必須があれば勉強はそこから
            "items": life_assignments.roulette_pool_items(db),          # ルーレット項目（未完了・有効。重点は3倍）
            "sheet": roulette_sheet.sheet_rows(sheet_view.view(db), names, ids),   # シート（出さない行は除く）
            "live": sorted(names)}                                      # 計測中の名前は必須・項目も出さない


def _pool_view(row: models.DailyState, inputs: dict) -> dict:
    """画面の「次の1つ」に出す、いまの段と候補（リールに並べる名前・段ごとの件数。読むだけ）"""
    stage, cands, counts = logic.roulette_candidates(row.mock_exam_done, **inputs)
    return {"stage": stage, "label": logic.STAGE_LABEL.get(stage, ""),
            "items": [{k: c.get(k) for k in ("title", "weight", "stage", "sheet_task_id", "kind", "days_left", "reasons",
                                            "today_min", "per_day", "focus")} for c in cands[:40]],
            "count": len(cands),
            "stages": [{"stage": s, "label": logic.STAGE_LABEL[s], "count": counts.get(s, 0)} for s in sorted(logic.STAGE_LABEL)]}


@router.get("/api/roulette/pool")
def roulette_pool(db: Session = Depends(get_db)):
    """いまルーレットを回したら出る段と候補（読むだけ。抽選はしない）"""
    return _pool_view(crud.get_or_create_state(db), _roulette_inputs(db))


@router.post("/api/roulette/roll")
def roulette_roll(db: Session = Depends(get_db)):
    """ルーレットを回す（回し直しもできる。集中モードは始めない）"""
    row = crud.get_or_create_state(db)
    game_ok = can_game(db)
    inputs = _roulette_inputs(db)
    options = logic.roll_once(
        crud.get_all_settings(db),
        last_was_refresh=row.last_was_refresh,
        force_study_only=row.force_study_only,
        mock_exam_done=row.mock_exam_done,
        can_game=game_ok,
        **inputs,
    )
    pool = _pool_view(row, inputs)
    crud.update_state(db, {"rolled_options": options})
    db.commit()
    return {
        "options": options,
        "study_only": row.last_was_refresh or row.force_study_only,
        "can_game": game_ok,
        "pool": pool,
    }


def deny_if_timer_running(db: Session) -> None:
    """集中モードを始めてよいか。小窓の手のタイマーが計測中・集中モードがすでに動いているなら 409（日本語の理由）。
    同じ時間を2つの計測で二重に数えない・先の計測の経過を消さない（2026-12-01）。
    自動のタイマーの間は始めてよい（自動の計測は集中モードの開始の時刻で止まる：services/autotimer）"""
    st = crud.state_view(db)
    cur = st.get("current_task") or {}
    if st.get("page") == "active" and cur and st.get("start_time"):
        raise HTTPException(status_code=409, detail=f"集中モードで「{cur.get('タスク') or '計測'}」を計測中です。"
                                                    "終了して記録してから始めてください")
    w = widget_state.widget
    if w.measuring() and not w.auto_id:
        raise HTTPException(status_code=409, detail=f"小窓で「{w.task or 'タスク未選択'}」を計測中です。"
                                                    "小窓のタイマーを止めてから始めてください")


@router.post("/api/roulette/choose")
def roulette_choose(body: schemas.ChooseBody, db: Session = Depends(get_db)):
    """実行タスクを選んで集中モードを開始（小窓の手のタイマーの計測中・集中モード中は 409：deny_if_timer_running）"""
    deny_if_timer_running(db)
    duration, is_mock = logic.pick_duration(crud.get_all_settings(db), body.category, body.task)
    # 振り返りで「終わった？」を聞く対象：今日の必須、または期限つきのルーレット項目
    is_mustdo = body.category == "勉強" and (
        body.task in quota.must_unfinished_titles(db)
        or any(a.title == body.task for a in life_assignments.due_items(db)))
    changes = {
        "current_task": {"カテゴリ": body.category, "タスク": body.task,
                         "duration": duration, "mustdo": is_mustdo,
                         # シートの行から始めた（記録をそのやることに結び付ける。2026-12-03）
                         "sheet_task_id": body.sheet_task_id.strip()},
        "start_time": clock.timestamp(),
        "force_study_only": False,
        "last_was_refresh": (body.category == "気分転換"),
        "rolled_options": None,
        "page": "active",
    }
    if is_mock:
        changes["mock_exam_done"] = True
    row = crud.update_state(db, changes)
    db.commit()
    widget_state.forget_stop()
    return crud.state_to_dict(row, db)


# ---------- 集中モード ----------
@router.post("/api/task/finish")
def task_finish(db: Session = Depends(get_db)):
    """■終了して記録する：この時点で履歴に記録し（習慣の自動完了もこの時点）、ふりかえりへ。
    ふりかえりは記録に「やったこと・満足度など」を書き足すだけ（ふりかえりを閉じても時間は消えない。2026-11-06）"""
    row, task = _current_task(db)
    now = clock.now()
    em = elapsed_minutes(row, now.timestamp())
    rec = sessions.record_session(db, category=task["カテゴリ"], content=task["タスク"], minutes=em,
                                  end_ts=now.timestamp(), now=now, sheet_task_id=str(task.get("sheet_task_id") or ""))
    counted = counting.summary(db, rec.intervals, rec.minutes, rec.credited)
    row = crud.update_state(db, {
        "pending_review": {"task": task["タスク"], "cat": task["カテゴリ"],
                           "em": em, "end": now.timestamp(), "mustdo": task.get("mustdo", False),
                           "log_id": rec.logs[-1].id, "today_min": rec.today_minutes,
                           "habit_done": True,   # 習慣の自動完了は記録の時点で済んでいる
                           # 計測 ○分のうち数えた ○分・数えなかった内訳（ふりかえりに出す。services/counting）
                           "counted": counted},
        "page": "review",
    })
    gate.publish_gate(db, now)
    db.commit()
    sessions.note_last_record(task["タスク"], now.timestamp(), counted, source="app")
    return crud.state_to_dict(row, db)


@router.post("/api/task/shorten")
def task_shorten(db: Session = Depends(get_db)):
    """🔁短い課題の早期修了→勉強のみで再抽選"""
    row, task = _current_task(db)
    now = clock.now()
    sessions.record_session(db, category="勉強(短縮修了)", content=task["タスク"],
                            minutes=elapsed_minutes(row, now.timestamp()), end_ts=now.timestamp(),
                            note="短い課題のため早期修了→再抽選", now=now,
                            sheet_task_id=str(task.get("sheet_task_id") or ""))
    state = gate.publish_gate(db, now)   # いま書いた記録も勉強時間に含めて判定する
    row = crud.update_state(db, {"current_task": None, "start_time": None})   # 終えた項目を「計測中」として除かない
    options = logic.roll_once(crud.get_all_settings(db), last_was_refresh=False,
                              force_study_only=True,
                              mock_exam_done=row.mock_exam_done,
                              can_game=bool(state["game_unlocked"]),
                              **_roulette_inputs(db))
    row = crud.update_state(db, {
        "last_was_refresh": False,
        "force_study_only": True,   # 再抽選は勉強のみ表示
        "rolled_options": options,
        "current_task": None,
        "start_time": None,
        "page": "dashboard",
    })
    db.commit()
    return crud.state_to_dict(row, db)


@router.post("/api/task/sos")
def task_sos(db: Session = Depends(get_db)):
    """🚨集中切れ！(SOS)：中断を記録してSOSページへ（「中断」は勉強時間に数えるが、習慣の完了には数えない）"""
    row, task = _current_task(db)
    now = clock.now()
    sessions.record_session(db, category="中断", content=task["タスク"],
                            minutes=elapsed_minutes(row, now.timestamp()), end_ts=now.timestamp(),
                            note="集中切れ", now=now)
    row = crud.update_state(db, {
        "sos_task": random.choice(SOS_LIST),
        "current_task": None,
        "start_time": None,
        "page": "sos",
    })
    gate.publish_gate(db, now)
    db.commit()
    return crud.state_to_dict(row, db)


@router.post("/api/sos/done")
def sos_done(db: Session = Depends(get_db)):
    """SOS明け：ダッシュボードへ戻る。次の抽選は勉強のみ"""
    row = crud.update_state(db, {
        "page": "dashboard",
        "force_study_only": True,  # SOS明けの次の抽選は勉強のみ
    })
    db.commit()
    return crud.state_to_dict(row, db)


# ---------- ふりかえり ----------
@router.post("/api/review/finish")
def review_finish(body: schemas.ReviewBody, db: Session = Depends(get_db)):
    """ふりかえりの確定。記録は「終了」を押したときに書いてある（task_finish）ので、詳細を書き足すだけ"""
    row = crud.get_or_create_state(db)
    pr = crud.state_to_dict(row, db).get("pending_review") or {}
    details = body.model_dump(include=set(sessions.DETAIL_KEYS)) if body.save_details else {}
    # 記録と習慣の自動完了は「終了」（task_finish）で済んでいる（log_id・habit_done が必ずある）
    if pr.get("log_id") and body.save_details:
        sessions.add_details(db.get(models.ActivityLog, pr["log_id"]), details)
    # 「終わった」と答えていたら、今日の必須（todo_items）に完了記録を付ける
    # 本体が記録した「必須だったか」（pr["mustdo"]）も確認する（画面から送られる値だけを信用しない）
    if body.remove_mustdo and pr.get("mustdo") and pr.get("task"):
        quota.complete_by_title(db, pr["task"], "full")
        # 同名の期限つきルーレット項目（旧・課題）も完了(100%)にする
        life_assignments.complete_assignment_by_label(db, pr["task"])
    row = crud.update_state(db, {
        "pending_review": None,
        "current_task": None,
        "start_time": None,
        "page": "dashboard",
    })
    gate.publish_gate(db)  # 解放判定を即時更新
    db.commit()
    return crud.state_to_dict(row, db)


# ---------- 全データリセット ----------
@router.post("/api/reset")
def reset_all(db: Session = Depends(get_db)):
    """全データリセット：履歴と今日の状態（実行中のタスク等）を消す。
    今日確定した勉強目標はそのまま（解除すると目標を下げてゲームを解放できてしまうため。2026-11-06）"""
    crud.delete_all_logs(db)
    row = crud.update_state(db, {
        "page": "dashboard", "current_task": None, "start_time": None,
        "rolled_options": None, "pending_review": None,
    })
    gate.publish_gate(db)
    db.commit()
    return crud.state_to_dict(row, db)
