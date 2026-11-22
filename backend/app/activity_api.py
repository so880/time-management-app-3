"""📷 「勉強ではない」状態の判定（2026-11-11 依頼者の承認）の API。決まりは services/activity.py（定数は policy.py）。

ワーカー（webcam_worker.py。合言葉つき・PC の中からだけ）
  GET  /api/activity/wanted   … 約2秒ごと：いま数値を取るか（タイマーが動いている・評価のラベルを選んでいる）
  POST /api/activity/samples  … 約10秒ごと：数値（画像は送らない）
画面（その他 › 在席判定 › 勉強ではない状態の判定。書き込みは PC の中からだけ）
  GET  /api/activity/state    … 段階・しきい値・評価のラベル・判定の記録と当たった割合
  POST /api/activity/eval     … 評価：いま選んでいるラベル（約2秒ごと。"" で止める）
  GET  /api/activity/report   … 評価の記録のラベル別の分数と混同行列（1分単位）
  POST /api/activity/suggest  … しきい値の案（保存しない）
  POST /api/activity/thresholds/apply … 案を当てはめる（本番の日に甘くする変更は制限中 423・翌日から）
  POST /api/activity/stage    … 段階を変える（本番から戻すのは制限中 423・翌日から）
小窓
  POST /api/activity/answer   … 「合っていましたか」の答え（記録するだけ。判定・数え方は変えない）
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import clock, crud, policy, remote_access, worker_secret
from .database import get_db
from .services import activity, quota

router = APIRouter()


def _require_local(request: Request) -> None:
    """PC の中からの要求だけ（スマホ・Tailscale 経由は 403）"""
    if remote_access.request_is_remote(request):
        raise HTTPException(status_code=403, detail="PC の中からだけ使えます（スマホからは使えません）")


def _require_worker(request: Request) -> None:
    """webcam_worker からの要求だけ（PC の中から、かつ合言葉が合うもの）"""
    _require_local(request)
    if not worker_secret.check(request.headers.get(worker_secret.HEADER)):
        raise HTTPException(status_code=403, detail="ワーカーの合言葉が違います")


# ---------- ワーカー ----------
@router.get("/api/activity/wanted")
def get_wanted(request: Request, db: Session = Depends(get_db)):
    _require_worker(request)
    return activity.wanted(crud.get_all_settings(db))


class Sample(BaseModel):
    ts: float
    face_score: float | None = Field(None, ge=0, le=1)
    face_w: float | None = Field(None, ge=0, le=2)
    face_cx: float | None = Field(None, ge=-1, le=2)
    face_cy: float | None = Field(None, ge=-1, le=2)
    pose_score: float | None = Field(None, ge=0, le=1)
    shoulder_w: float | None = Field(None, ge=0, le=2)
    shoulder_cy: float | None = Field(None, ge=-1, le=2)
    head_pitch: float | None = Field(None, ge=-20, le=20)
    head_drop: float | None = Field(None, ge=-20, le=20)
    hands: int | None = Field(None, ge=0, le=10)
    phone_score: float | None = Field(None, ge=0, le=1)
    phone_hand: bool | None = None
    idle_sec: float | None = Field(None, ge=0)


class SamplesBody(BaseModel):
    samples: list[Sample] = Field(default_factory=list, max_length=120)


@router.post("/api/activity/samples")
def post_samples(body: SamplesBody, request: Request, db: Session = Depends(get_db)):
    _require_worker(request)
    res = activity.record_samples(db, [s.model_dump() for s in body.samples])
    db.commit()
    return {"ok": True, **res}


# ---------- 画面 ----------
def _state(db: Session) -> dict:
    s = crud.get_all_settings(db)
    now_ts = clock.timestamp()
    evs = activity.events(db)
    return {"stage": activity.stage_info(s), "thresholds": activity.thresholds(s),
            "eval": activity.eval_label(now_ts), "timer_running": activity.timer_span(now_ts) is not None,
            "labels": [{"key": k, "name": activity.LABEL_NAMES[k], "study": k in policy.ACTIVITY_STUDY_LABELS}
                       for k in policy.ACTIVITY_LABELS],
            "today": activity.counts_today(db), "events": evs[:20], "accuracy": activity.accuracy(evs),
            "notice": activity.widget_notice(now_ts),
            "rules": {"phone_ratio": policy.ACTIVITY_PHONE_MINUTE_RATIO,
                      "recline_ratio": policy.ACTIVITY_RECLINE_MINUTE_RATIO,
                      "recline_run_min": policy.ACTIVITY_RECLINE_RUN_MIN,
                      "phone_idle_sec": policy.ACTIVITY_PHONE_MIN_IDLE_SEC,
                      "min_samples_per_min": policy.ACTIVITY_MIN_SAMPLES_PER_MIN,
                      "keep_days": policy.ACTIVITY_KEEP_DAYS, "keep_labeled_days": policy.ACTIVITY_KEEP_LABELED_DAYS}}


@router.get("/api/activity/state")
def get_state(db: Session = Depends(get_db)):
    return _state(db)


class EvalBody(BaseModel):
    label: str = Field("", max_length=10)


@router.post("/api/activity/eval")
def post_eval(body: EvalBody, request: Request, db: Session = Depends(get_db)):
    """評価のラベル（画面が約2秒ごとに送る。"" で止める。画面を閉じると15秒で止まる）"""
    _require_local(request)
    if body.label and body.label not in policy.ACTIVITY_LABELS:
        raise HTTPException(status_code=422, detail="ラベルが違います")
    activity.set_eval_label(body.label)
    now_ts = clock.timestamp()
    return {"eval": activity.eval_label(now_ts), "today": activity.counts_today(db)}


@router.get("/api/activity/report")
def get_report(db: Session = Depends(get_db)):
    return activity.report(db)


@router.post("/api/activity/suggest")
def post_suggest(request: Request, db: Session = Depends(get_db)):
    _require_local(request)
    return activity.suggest(db)


@router.post("/api/activity/thresholds/apply")
def apply_suggestion(request: Request, db: Session = Depends(get_db)):
    """しきい値の案（評価の記録から本体が作り直したもの）を当てはめる。画面から数値は受け取らない。
    本番の日に甘くする（判定が出にくくなる）変更・基準を作り直す変更は、制限中は 423、そうでなければ翌日から"""
    _require_local(request)
    sug = activity.suggest(db)
    if not sug.get("ok"):
        raise HTTPException(status_code=409, detail="案を出せません：" + "／".join(sug.get("notes") or []))
    value, looser = activity.thresholds_change(crud.get_all_settings(db), sug["thresholds"], sug["baseline"])
    if looser:
        quota.deny_if_locked(db, "勉強ではない状態の判定のしきい値を甘くすること")
    crud.set_setting(db, activity.KEY_THRESHOLDS, value)
    db.commit()
    return {**_state(db), "pending": looser}


class StageBody(BaseModel):
    stage: str


@router.post("/api/activity/stage")
def post_stage(body: StageBody, request: Request, db: Session = Depends(get_db)):
    """段階を変える。記録だけ：評価の結果（基準）が要る。本番：記録だけの段階からだけ（本人が押したときだけ）。
    本番から戻す（記録だけ・評価）は、制限中は 423、そうでなければ翌日から"""
    _require_local(request)
    if body.stage not in policy.ACTIVITY_STAGES:
        raise HTTPException(status_code=422, detail="段階が違います")
    s = crud.get_all_settings(db)
    cur = activity.stage_info(s)["stage"]
    th = activity.thresholds(s)
    if body.stage in ("record", "on") and th["baseline"] is None:
        raise HTTPException(status_code=409, detail="先に評価をして、しきい値の案を当てはめてください（基準がありません）")
    if body.stage == "on" and cur not in ("record", "on"):
        raise HTTPException(status_code=409, detail="本番にするのは「記録だけ」で確かめてからです")
    value, looser = activity.stage_change(s, body.stage)
    if looser:
        quota.deny_if_locked(db, "勉強ではない状態の判定を本番から戻すこと")
    crud.set_setting(db, activity.KEY_STAGE, value)
    db.commit()
    return {**_state(db), "pending": looser}


class AnswerBody(BaseModel):
    id: str = Field(..., max_length=20)
    answer: str = Field(..., pattern="^(yes|no)$")


@router.post("/api/activity/answer")
def post_answer(body: AnswerBody, request: Request, db: Session = Depends(get_db)):
    """「合っていましたか」の答え。記録してしきい値の見直しに使うだけ（判定・数え方は変えない）"""
    _require_local(request)
    n = activity.answer(db, body.id, body.answer)
    if not n:
        raise HTTPException(status_code=404, detail="その判定の記録が見つかりません")
    db.commit()
    return {"ok": True, "rows": n}
