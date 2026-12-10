"""シート（Google スプレッドシート）の画面の API（2026-12-03 スプレッドシート連携 第2段階）。

読むのは写しから（Apps Script は呼ばない）。読み直し・書き込みは sheet_sync。
書く口はどれも PC の中からだけ（remote_access.require_local。REMOTE_WRITE_PATHS には足さない：スマホのホームからは読むだけ）。
シートのやることは並べて出すだけで、制限の判定（解放の条件・必須）には使わない（第5段階で決める）。
上限の分数の変更は、制限中は 423（Google 連携の変更と同じ判定：gate_api.require_gas_change_allowed）。
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import gate_api, gcal_sync, remote_access, sheet_sync
from .database import get_db
from .services import sheet_time, sheet_view

router = APIRouter()


def _view(db: Session) -> dict:
    """画面の形に、シートに要る Apps Script の版を添える（設定画面の案内に使う）"""
    return {**sheet_view.view(db), "min_gas_version": gcal_sync.SHEET_MIN_GAS_VERSION}


class CompleteBody(BaseModel):
    id: str
    minutes: int | None = Field(default=None, ge=0, le=sheet_sync.MINUTES_MAX)   # 実際(分)。無ければシートのやった時間
    review: str = Field(default="", max_length=sheet_sync.REVIEW_MAX)


class IdBody(BaseModel):
    id: str


class MemoBody(BaseModel):
    text: str = Field(max_length=sheet_sync.MEMO_MAX)


class LinkBody(BaseModel):
    log_id: int
    task_id: str


class AskBody(BaseModel):
    id: str
    answer: str   # all_done／not_yet


class ResolveBody(BaseModel):
    kind: str     # time／outbox
    key: str      # time：結び付きの行の番号／outbox：req_id
    answer: str   # added／resend／drop


class CapBody(BaseModel):
    minutes: int


@router.get("/api/sheet/view")
def sheet_get_view(db: Session = Depends(get_db)):
    """写しから画面の形を返す（Apps Script は呼ばない）"""
    out = _view(db)
    db.rollback()
    return out


@router.post("/api/sheet/refresh")
def sheet_refresh(request: Request, db: Session = Depends(get_db)):
    """読み直す（前に読もうとしてから30秒以内なら読まずに写しを返す）。画面を開いた・待機中のタブから戻ったときに呼ぶ"""
    remote_access.require_local(request)
    sheet_sync.flush(db)
    sheet_sync.refresh(db, force=True)
    return _view(db)


@router.get("/api/sheet/complete_preview/{task_id}")
def sheet_complete_preview(task_id: str, db: Session = Depends(get_db)):
    """完了のシートの初期値（実際(分)＝シートのやった時間＋まだ送っていない数えた分）"""
    return sheet_sync.complete_preview(db, task_id)


@router.post("/api/sheet/complete")
def sheet_complete(body: CompleteBody, request: Request, db: Session = Depends(get_db)):
    remote_access.require_local(request)
    return sheet_sync.complete(db, body.id, body.minutes, body.review)


@router.post("/api/sheet/pending_clear")
def sheet_pending_clear(body: IdBody, request: Request, db: Session = Depends(get_db)):
    remote_access.require_local(request)
    return sheet_sync.pending_clear(db, body.id)


@router.post("/api/sheet/memo")
def sheet_memo(body: MemoBody, request: Request, db: Session = Depends(get_db)):
    remote_access.require_local(request)
    return sheet_sync.memo_add(db, body.text)


@router.get("/api/sheet/linkable")
def sheet_linkable(db: Session = Depends(get_db)):
    """あとからやることに付けられる記録（今日と昨日の PC の勉強の記録で、まだ付いていないもの）"""
    return {"logs": sheet_time.linkable_logs(db)}


@router.post("/api/sheet/link")
def sheet_link(body: LinkBody, request: Request, db: Session = Depends(get_db)):
    """今日と昨日の PC の勉強の記録を、あとからやることに付ける（自動のタイマーの記録など）"""
    remote_access.require_local(request)
    try:
        row = sheet_time.link_log(db, body.log_id, body.task_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    db.commit()
    out = {"ok": True, "row_id": row.id, "credited": row.credited}
    sheet_sync.update_asks(db)   # 付けた分で今日の分に達したら問いを出す（問いを足すのは sheet_sync だけ）
    return out


@router.post("/api/sheet/ask")
def sheet_ask(body: AskBody, request: Request, db: Session = Depends(get_db)):
    remote_access.require_local(request)
    return sheet_sync.answer_ask(db, body.id, body.answer)


@router.get("/api/sheet/task/{task_id}/time")
def sheet_task_time(task_id: str, db: Session = Depends(get_db)):
    """そのやることにかけた時間の履歴（計測した分・数えた分・日ごと・合計）"""
    tid = sheet_time.clean_id(task_id)
    if not tid:
        raise HTTPException(status_code=422, detail="やることの ID の形が違います")
    return sheet_time.history(db, tid)


@router.post("/api/sheet/resolve")
def sheet_resolve(body: ResolveBody, request: Request, db: Session = Depends(get_db)):
    remote_access.require_local(request)
    return sheet_sync.resolve(db, body.kind, body.key, body.answer)


@router.put("/api/sheet/cap")
def sheet_cap(body: CapBody, request: Request, db: Session = Depends(get_db)):
    """1日あたりの必要時間の上限（分）。制限中は 423"""
    remote_access.require_local(request)
    gate_api.require_gas_change_allowed(db)
    return sheet_sync.cap_set(db, body.minutes)
