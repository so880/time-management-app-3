"""⏱ 自動のタイマー（2026-11-19 依頼者の決定）の API。決まりは services/autotimer.py（定数は policy.py の AUTOTIMER_*）。

始める・止めるの判断は main が約5秒ごとに widget_api.autotimer_tick で行い、小窓へは /api/widget/command で伝える。
ワーカー（pc_tracker.py。合言葉つき・PC の中からだけ）
  POST /api/autotimer/pc       … 約10秒ごと：PC の様子（ゲーム・動画サイトが開いているか。ウィンドウのタイトルは送らない）
画面・小窓（書き込みは PC の中からだけ。スマホ（Tailscale・Apps Script）からは答えられない：remote_access.REMOTE_WRITE_PATHS に入れない）
  GET  /api/autotimer/status   … オン・オフ、いまの様子（自動で計測中・始めない理由）、答え待ちの数
  GET  /api/autotimer/pending  … 今日の保留（時刻・分数・席にいた分の見込み）と、答えの選択肢（今日の習慣）
  POST /api/autotimer/answer   … 保留への答え（勉強／習慣／いいえ）
  PUT  /api/autotimer/config   … オン・オフ（オフにするのは数えられる時間が減るだけなので、いつでもできる）
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import crud, policy, remote_access, schemas, sessions, worker_secret
from .database import get_db
from .services import autotimer

router = APIRouter()


def _require_local(request: Request) -> None:
    """PC の中からの要求だけ（スマホ・Tailscale 経由は 403）"""
    if remote_access.request_is_remote(request):
        raise HTTPException(status_code=403, detail="PC の中からだけ使えます（スマホからは答えられません）")


def _require_worker(request: Request) -> None:
    """ワーカー（pc_tracker）からの要求だけ（PC の中から、かつ合言葉が合うもの）"""
    _require_local(request)
    if not worker_secret.check(request.headers.get(worker_secret.HEADER)):
        raise HTTPException(status_code=403, detail="ワーカーの合言葉が違います")


@router.post("/api/autotimer/pc")
def post_pc(body: schemas.AutoTimerPc, request: Request):
    _require_worker(request)
    autotimer.note_pc(body.game, body.video, body.game_name)
    return {"ok": True, "interval_sec": policy.AUTOTIMER_PC_REPORT_SEC}


@router.get("/api/autotimer/status")
def get_status(db: Session = Depends(get_db)):
    s = crud.get_all_settings(db)
    return {"enabled": autotimer.enabled(s), "status": autotimer.status(), "pending": autotimer.pending_count(),
            "rules": {"start_min": policy.AUTOTIMER_START_MIN, "away_stop_min": policy.AUTOTIMER_AWAY_STOP_MIN,
                      "phone_stop_min": policy.AUTOTIMER_PHONE_STOP_MIN,
                      "min_pending_min": policy.AUTOTIMER_MIN_PENDING_MIN,
                      "cooldown_min": policy.AUTOTIMER_COOLDOWN_MIN}}


@router.get("/api/autotimer/pending")
def get_pending(db: Session = Depends(get_db)):
    return autotimer.pending_list(db)


@router.post("/api/autotimer/answer")
def post_answer(body: schemas.AutoTimerAnswer, request: Request, db: Session = Depends(get_db)):
    _require_local(request)
    try:
        out = autotimer.answer(db, body.id, body.choice, body.habit)
        db.commit()
    except autotimer.AnswerError as e:
        db.rollback()
        raise HTTPException(status_code=e.status, detail=e.detail) from None
    except Exception:
        db.rollback()
        autotimer.forget_saved()   # 保存できなかった：次に DB から読み直す
        raise
    sessions.bump_record_rev()   # 画面・小窓に「記録が増えた」と知らせる（widget/status の rev）
    return out


@router.put("/api/autotimer/config")
def put_config(body: schemas.AutoTimerConfig, request: Request, db: Session = Depends(get_db)):
    _require_local(request)
    crud.set_setting(db, autotimer.KEY_ENABLED, bool(body.enabled))
    db.commit()
    return {"ok": True, "enabled": bool(body.enabled)}
