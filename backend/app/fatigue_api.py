"""「疲れた」の記録の一覧・集計・取り消し（2026-12-03 依頼者の決定 5）。押す口（POST /api/fatigue）は widget_api
（計測の様子を本体が知っているため）。記録だけで、制限・数え方には使わない。PC の中からだけ消せる"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import remote_access
from .database import get_db
from .services import fatigue

router = APIRouter()


@router.get("/api/fatigue")
def fatigue_list(days: int = fatigue.SUMMARY_DAYS, db: Session = Depends(get_db)):
    """直近 days 日の記録と集計（何分くらいで疲れるか・やることごと・時刻ごと）"""
    return fatigue.summary(db, days)


@router.delete("/api/fatigue/{mark_id}")
def fatigue_delete(mark_id: int, request: Request, db: Session = Depends(get_db)):
    """押しまちがいを消す"""
    remote_access.require_local(request)
    if not fatigue.remove(db, mark_id):
        raise HTTPException(status_code=404, detail="その記録はありません")
    db.commit()
    return {"ok": True}
