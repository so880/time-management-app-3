"""💼 面接などの特例（AI 審査版。2026-11-03 依頼者の指示）

目的：面接・面談・選考などの「本当に必要な用事」のときだけ、Gemini に頼らずに制限を止められる手段。
ただし本人の一存では通らない（事前登録＋Claude の審査）。

流れ
  1. 申請（制限タブ）：開始の exemptions.MIN_LEAD_HOURS（24）時間以上前に、日付・開始/終了・会社名・種類・根拠を登録
     → exemption_requests テーブルに status="pending" で保存し、logs/exemption_requests.json に書き出す（Claude が読む）
  2. 審査（Claude）：Claude（このチャット or 定期タスク）が logs/exemption_requests.json を読み、
     docs/EXEMPTION_REVIEW.md の基準で判断して logs/claude_exemptions.json に承認／却下を書く
  3. 反映：本体は claude_exemptions.json の決定だけを有効にする。承認された申請は
     その時間帯（前後 exemptions.MARGIN_MIN 分）に gate.exemption_windows → 全制限解除・HabitLock なし・カメラ停止
  4. 制限：1件 exemptions.MAX_MINUTES（180）分まで、承認は週 exemptions.WEEK_CAP（3）件まで（超えた分は無効）。全件を記録

読むだけ／書く の分け方
  - exemptions.approved_windows・list_exemptions（GET）… 決定ファイルを読んでその場で当てはめるだけ（DB・ファイルに書かない）
  - exemptions.sync_requests … 決定を表に書き写し、古い申請を消し、logs/exemption_requests.json を書き直す。
    本体の60秒ごとの定期処理（gate_api.refresh_once）と、申請・取り下げのときに呼ぶ

抜け道にならないために
  - 申請は24時間以上前のものだけ（当日の思いつきは不可）。作成日時は本体が付ける
  - 承認の権限はファイル（claude_exemptions.json）にあり、画面からは承認できない
  - 週3件・1件3時間の上限は本体側でも数える（Claude が間違えても超えない）
  - 注意（正直な範囲）：決定ファイル（logs/claude_exemptions.json）と DB は、普段のユーザーの権限で書ける場所にある。
    管理者権限がなくても、ファイルを直接書き換えれば承認を作れる。これは「本人がファイル・DB を直接書き換える」
    のと同じ扱いで、このアプリでは防がない（依頼者了承の範囲。想定する相手と範囲は docs/SECURITY.md）。
    防いでいるのは画面・API からの承認だけ
"""
import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock, models, policy, schemas
from .database import get_db
from .services import exemptions

router = APIRouter()
logger = logging.getLogger(__name__)


class RequestBody(BaseModel):
    date: str          # "YYYY-MM-DD"
    start: str         # "HH:MM"
    end: str
    company: str       # 会社・団体名
    kind: str          # exemptions.KINDS のどれか
    evidence: str      # 根拠（案内メールの件名・予約ページ・担当者など）


def create_request(db: Session, body: RequestBody, now: datetime | None = None) -> dict:
    now = now or clock.now()
    d = clock.parse_date(body.date)
    if d is None or len(body.date.strip()) != 10:
        raise HTTPException(status_code=422, detail="日付は YYYY-MM-DD で入力してください")
    start, end = schemas.require_hm(body.start, "開始時刻"), schemas.require_hm(body.end, "終了時刻")
    if start >= end:
        raise HTTPException(status_code=422, detail="終了時刻は開始時刻より後にしてください")
    minutes = policy.span_minutes(start, end)
    if minutes > exemptions.MAX_MINUTES:
        raise HTTPException(status_code=422, detail=f"1件は {exemptions.MAX_MINUTES} 分以内にしてください（前後{exemptions.MARGIN_MIN}分は自動で付きます）")
    start_dt = datetime.strptime(f"{d.isoformat()} {start}", "%Y-%m-%d %H:%M")
    if not policy.lead_ok(clock.now_str(now), start_dt):
        raise HTTPException(status_code=422,
                            detail=f"特例の申請は開始の {exemptions.MIN_LEAD_HOURS} 時間以上前に行ってください（当日の分は解除申請＝AI審査へ）")
    company = (body.company or "").strip()
    kind = (body.kind or "").strip()
    evidence = (body.evidence or "").strip()
    if len(company) < exemptions.MIN_COMPANY:
        raise HTTPException(status_code=422, detail="会社・団体名を入力してください")
    if kind not in exemptions.KINDS:
        raise HTTPException(status_code=422, detail="種類は " + "／".join(exemptions.KINDS) + " から選んでください")
    if len(evidence) < exemptions.MIN_EVIDENCE:
        raise HTTPException(status_code=422, detail="根拠（案内メールの件名・予約ページ・担当者名など）を書いてください")
    dup = db.execute(select(models.ExemptionRequest).where(
        models.ExemptionRequest.date == d.isoformat(), models.ExemptionRequest.start == start,
        models.ExemptionRequest.status.in_(("pending", "approved")))).scalars().first()
    if dup is not None:
        raise HTTPException(status_code=409, detail="同じ日時の申請がすでにあります")
    row = models.ExemptionRequest(id=uuid.uuid4().hex[:8], created=clock.now_str(now),
                                  date=d.isoformat(), start=start, end=end, minutes=minutes,
                                  company=company[:60], kind=kind, evidence=evidence[:300], status="pending")
    db.add(row)
    db.flush()
    exemptions.sync_requests(db)
    db.commit()
    exemptions._log(f"requested: {row.date} {start}-{end} {company} {kind} id={row.id} / {evidence[:80]}")
    return exemptions._to_dict(row)


@router.get("/api/gate/exemptions")
def list_exemptions(db: Session = Depends(get_db)):
    """制限タブ用：申請一覧（新しい順）・今日の有効な特例・ルール"""
    reqs = exemptions.merged_requests(db)
    today = clock.today_str()
    return {"requests": sorted(reqs, key=lambda r: (r.get("date", ""), r.get("start", "")), reverse=True),
            "today": exemptions.approved_windows(db, today),
            "rules": {"min_lead_hours": exemptions.MIN_LEAD_HOURS, "max_minutes": exemptions.MAX_MINUTES, "margin_min": exemptions.MARGIN_MIN,
                      "week_cap": exemptions.WEEK_CAP, "kinds": list(exemptions.KINDS), "criteria": exemptions.CRITERIA,
                      "decision_file": str(exemptions.DEC_FILE), "request_file": str(exemptions.REQ_FILE)}}


@router.post("/api/gate/exemption_request")
def post_request(body: RequestBody, db: Session = Depends(get_db)):
    return create_request(db, body)


@router.post("/api/gate/exemption_request/{req_id}/cancel")
def cancel_request(req_id: str, db: Session = Depends(get_db)):
    """申請の取り下げ（特例を使わない方向なのでいつでも可）"""
    hit = db.get(models.ExemptionRequest, req_id)
    if hit is None:
        raise HTTPException(status_code=404, detail="その申請が見つかりません")
    hit.status = "cancelled"
    db.flush()
    exemptions.sync_requests(db)
    db.commit()
    exemptions._log(f"cancelled: id={req_id}")
    return {"ok": True}
