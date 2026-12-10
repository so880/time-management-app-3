"""Apps Script の管理の API（PC の中からだけ。2026-12-03）。

- POST /api/gcal/token_rotate … PC の合言葉を、誰も値を見ずに新しくする（gcal_sync.rotate_token）。
  制限中は /api/settings からの Google 連携の URL・合言葉の変更と同じ判定で 423（gate_api.require_gas_change_allowed）。
  受け取る値は無い（URL も合言葉も変えられない。新しい値は本体が作る）
- POST /api/gcal/sheet/{step} … 第3部（シートの切り替えと準備）を1段階ずつ（gcal_sync.sheet_admin）。
  tools/sheet_setup_run.py が呼ぶ。合言葉は本体が持っている値を本体の中で使う
"""
from fastapi import APIRouter, Body, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import gate_api, gcal_sync, remote_access
from .database import get_db

router = APIRouter()


@router.post("/api/gcal/token_rotate")
def token_rotate(request: Request, db: Session = Depends(get_db)):
    remote_access.require_local(request)
    gate_api.require_gas_change_allowed(db)
    return gcal_sync.rotate_token(db)


class SheetStepBody(BaseModel):
    sheet_id: str = ""   # sheet-id の段階だけ使う（ID か、シートの URL）


@router.post("/api/gcal/sheet/{step}")
def sheet_step(step: str, request: Request, body: SheetStepBody | None = Body(default=None),
               db: Session = Depends(get_db)):
    remote_access.require_local(request)
    return gcal_sync.sheet_admin(db, step, body.sheet_id if body else "")
