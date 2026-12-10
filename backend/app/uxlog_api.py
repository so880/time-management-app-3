"""画面の操作の記録（UX ログ）の API（2026-12-03）。保存の決まりは services/uxlog.py、分析は services/uxlog_analysis.py、
説明は docs/UXLOG.md。

  GET    /api/ux/config  … オン・オフと、この画面から送ってよいか（accepting：オンで、PC の中から開いたときだけ true）
  PUT    /api/ux/config  … オン・オフ（既定はオフ。本人が設定でオンにする。オフはいつでも）
  POST   /api/ux/events  … 画面がまとめて送る記録（数秒ごと・タブを離れるときは sendBeacon）
  GET    /api/ux/report  … 分析（その他 › 操作の記録 の画面。?days=1〜30）
  DELETE /api/ux/events  … 記録を全部消す

書き込み・分析は PC の中からだけ（remote_access.require_local）。スマホ（Tailscale 経由）からは受けない：
入口の remote_guard も REMOTE_WRITE_PATHS に無い書き込みを断るが、ここでも断る。
理由：記録は「何時に何をしたか」を表す私的なものなので、遠くから書ける口・読める口を増やさない
（スマホの使い方は PC と画面の大きさ・操作が違い、混ぜると分析も読み違える）
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import clock, crud, remote_access
from .database import get_db
from .services import uxlog, uxlog_analysis

router = APIRouter()

LOCAL_ONLY_DETAIL = "操作の記録は PC の中からだけ使えます"


class UxConfig(BaseModel):
    enabled: bool


async def read_body_limited(request: Request) -> bytes:
    """本文を上限（uxlog.MAX_BODY_BYTES）まで読む。超えたら 413（全部を読み込む前に止める）"""
    size = request.headers.get("content-length")
    if size is not None and size.isdigit() and int(size) > uxlog.MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="記録が大きすぎます")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > uxlog.MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="記録が大きすぎます")
    return bytes(buf)


def _is_on(db: Session) -> bool:
    return uxlog.enabled(crud.get_setting(db, uxlog.KEY_ENABLED))


@router.get("/api/ux/config")
def get_config(request: Request, db: Session = Depends(get_db)):
    on = _is_on(db)
    return {"enabled": on, "accepting": on and not remote_access.request_is_remote(request),
            "keep_days": uxlog.KEEP_DAYS}


@router.put("/api/ux/config")
def put_config(body: UxConfig, request: Request, db: Session = Depends(get_db)):
    remote_access.require_local(request, LOCAL_ONLY_DETAIL)
    crud.set_setting(db, uxlog.KEY_ENABLED, bool(body.enabled))
    db.commit()
    return {"ok": True, "enabled": bool(body.enabled)}


@router.post("/api/ux/events")
def post_events(request: Request, raw: bytes = Depends(read_body_limited), db: Session = Depends(get_db)):
    remote_access.require_local(request, LOCAL_ONLY_DETAIL)
    if not _is_on(db):
        raise HTTPException(status_code=409, detail="操作の記録はオフです")
    try:
        obj = json.loads(raw.decode("utf-8"))
        events, dropped = uxlog.sanitize_batch(obj, int(clock.timestamp() * 1000))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=422, detail="記録の形が違います") from None
    out = uxlog.append(events)
    return {"ok": True, "accepted": out["accepted"], "dropped": dropped + len(events) - out["accepted"],
            "full": out["full"]}


@router.get("/api/ux/report")
def get_report(request: Request, days: int = Query(7, ge=1, le=uxlog.KEEP_DAYS)):
    remote_access.require_local(request, LOCAL_ONLY_DETAIL)
    start, end = uxlog.period(days)
    rep = uxlog_analysis.build_report(uxlog.read_days(start, end), {"from": start, "to": end, "days": days})
    rep["text"] = uxlog_analysis.report_text(rep)
    return rep


@router.delete("/api/ux/events")
def delete_events(request: Request):
    remote_access.require_local(request, LOCAL_ONLY_DETAIL)
    return {"ok": True, "deleted": uxlog.delete_all()}
