"""💼 面接などの特例（AI 審査版）の申請と決定。流れと決まりは exemption_api の説明を参照。

- approved_windows（読むだけ）… 決定ファイルを読んでその場で当てはめる（DB・ファイルに書かない）
- sync_requests … 決定を表に書き写し、古い申請を消し、logs/exemption_requests.json を書き直す（commit は呼び出し側）
"""
import json
import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock, config, models, policy

logger = logging.getLogger(__name__)

LOGS = config.LOG_DIR
REQ_FILE = LOGS / "exemption_requests.json"     # 本体が書く（Claude が読む）
DEC_FILE = LOGS / "claude_exemptions.json"      # Claude が書く（本体が読む）
UNLOCK_LOG = LOGS / "emergency_unlock.log"


# 種類・事前登録の時間・前後の余白は Google カレンダーの特例と共通（policy.py）
KINDS = policy.EXEMPT_KINDS
MIN_LEAD_HOURS = policy.EXEMPT_MIN_LEAD_HOURS   # 申請は開始の24時間以上前
MAX_MINUTES = policy.EXEMPT_MAX_MINUTES       # 1件の長さ（前後の余白は別）
MARGIN_MIN = policy.EXEMPT_MARGIN_MIN           # 前後の余白（準備・移動）
WEEK_CAP = policy.EXEMPT_WEEK_CAP             # 承認は週3件まで（月曜はじまり）
MIN_COMPANY = 2
MIN_EVIDENCE = 5
KEEP_DAYS = 60           # 履歴を残す日数
CRITERIA = (
    "承認するのは『実在の企業・団体の、具体的な選考（面接・面談・説明会・試験など）で、"
    "日時が確定していて、根拠（案内メールの件名・予約ページ・担当者名など）がある』申請だけ。"
    "『準備したい』『勉強のため』『気分転換』『念のため』は却下。会社名が曖昧（A社・某社）も却下。"
    f"1件 {MAX_MINUTES} 分以内、週 {WEEK_CAP} 件以内。迷ったら却下し、理由を書く。"
)


def _log(line: str) -> None:
    """申請と決定の記録（logs/emergency_unlock.log。stop_guard の解除申請と同じファイル）"""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(UNLOCK_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{clock.now_str()}] [exemption] {line}\n")
    except OSError:
        logger.exception("特例の記録を書けません")


def _to_dict(r: models.ExemptionRequest) -> dict:
    """画面・決定ファイルに出す形"""
    return {"id": r.id, "created": r.created, "date": r.date, "start": r.start, "end": r.end,
            "minutes": r.minutes, "company": r.company, "kind": r.kind, "evidence": r.evidence,
            "status": r.status, "over_cap": bool(r.over_cap),
            "decision": ({"reason": r.decision_reason, "at": r.decision_at, "by": r.decision_by}
                         if r.status in ("approved", "rejected") else None)}


def _keep_limit() -> str:
    return clock.shift_day(clock.today_str(), -KEEP_DAYS)


def _rows(db: Session) -> list[models.ExemptionRequest]:
    """保持期間（KEEP_DAYS）内の申請を作成順に（読むだけ。古い申請を消すのは sync_requests）"""
    return list(db.execute(select(models.ExemptionRequest)
                           .where(models.ExemptionRequest.date >= _keep_limit())
                           .order_by(models.ExemptionRequest.created)).scalars().all())


def load_decisions() -> dict[str, dict]:
    """Claude が書いた決定ファイル。無い・壊れていれば空（＝承認なし。制限は外れない方向）"""
    try:
        data = json.loads(DEC_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.exception("特例の決定ファイル %s を読めません。承認なしとして扱います", DEC_FILE)
        return {}
    out = {}
    for d in data.get("decisions", []) if isinstance(data, dict) else []:
        if isinstance(d, dict) and d.get("request_id"):
            out[str(d["request_id"])] = d
    return out


def write_requests_file(reqs: list[dict]) -> None:
    """Claude が読む用（審査待ちを先頭に、直近のものだけ）"""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        pending = [r for r in reqs if r.get("status") == "pending"]
        others = [r for r in reqs if r.get("status") != "pending"][-20:]
        REQ_FILE.write_text(json.dumps({
            "updated": clock.now_str(),
            "how_to_decide": CRITERIA,
            "decision_file": str(DEC_FILE),
            "decision_format": {"decisions": [{"request_id": "<id>", "approved": True, "reason": "<理由>",
                                               "at": "YYYY-MM-DD HH:MM", "by": "claude"}]},
            "pending": pending, "recent": others,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        logger.exception("特例の申請ファイル %s を書けません", REQ_FILE)


def _week_key(day: str) -> str:
    d = datetime.strptime(day, "%Y-%m-%d").date()
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _merged(rows: list[models.ExemptionRequest], decs: dict) -> list[dict]:
    """申請に Claude の決定と週の上限を当てはめた一覧（表は書き換えない）。
    週の上限：承認済みを作成順に数え、WEEK_CAP 件目までだけ有効（over_cap=True は無効）"""
    out = []
    per_week: dict[str, int] = {}
    for r in rows:
        x = _to_dict(r)
        d = decs.get(str(r.id))
        if d is not None and r.status != "cancelled":
            x["status"] = "approved" if d.get("approved") else "rejected"
            x["decision"] = {"reason": str(d.get("reason") or "")[:300], "at": str(d.get("at") or ""),
                             "by": str(d.get("by") or "claude")}
        over = False
        if x["status"] == "approved":
            wk = _week_key(x["date"])
            per_week[wk] = per_week.get(wk, 0) + 1
            over = per_week[wk] > WEEK_CAP
        x["over_cap"] = over
        out.append(x)
    return out


def merged_requests(db: Session) -> list[dict]:
    """申請に Claude の決定を反映した一覧（読むだけ）"""
    return _merged(_rows(db), load_decisions())


def sync_requests(db: Session) -> list[dict]:
    """決定を表に書き写し（変わったものは記録に残す）、保持期間より古い申請を消し、
    Claude が読む申請ファイルを書き直す。commit は呼び出し側"""
    for r in db.execute(select(models.ExemptionRequest)
                        .where(models.ExemptionRequest.date < _keep_limit())).scalars().all():
        db.delete(r)
    rows = _rows(db)
    merged = _merged(rows, load_decisions())
    for r, x in zip(rows, merged):
        dec = x.get("decision") or {}
        if r.status != x["status"] or (x["status"] in ("approved", "rejected")
                                       and r.decision_reason != dec.get("reason")):
            r.status = x["status"]
            r.decision_reason, r.decision_at, r.decision_by = dec.get("reason", ""), dec.get("at", ""), dec.get("by", "")
            _log(f"{r.status}: {r.date} {r.start}-{r.end} {r.company} {r.kind} id={r.id} / {r.decision_reason}")
        if bool(r.over_cap) != x["over_cap"]:
            r.over_cap = x["over_cap"]
    db.flush()
    write_requests_file(merged)   # Claude が読む一覧はいつも最新にする（変化が無くても上書き）
    return merged


def approved_windows(db: Session, day: str) -> list[dict]:
    """その日に有効な特例（Claude 承認済み・週上限内）。前後 MARGIN_MIN 分を含めた時間帯（読むだけ）。
    有効かどうかは **いまの決定ファイル** で決める（表の status は履歴用。表だけ書き換えても効かない）"""
    out = []
    decs = load_decisions()
    for r in _merged(_rows(db), decs):
        if r.get("status") != "approved" or r.get("over_cap") or r.get("date") != day:
            continue
        d = decs.get(str(r.get("id")))
        if not d or not d.get("approved"):
            continue   # 表に approved と残っていても、いまの決定ファイルに承認が無ければ無効
        start, end = policy.norm_hm(r.get("start")), policy.norm_hm(r.get("end"))
        if not start or not end:
            continue
        # 念のため（作成時にも弾いている）：開始の24時間以上前に申請されたものだけ
        if not policy.lead_ok(r.get("created"), datetime.strptime(f"{day} {start}", "%Y-%m-%d %H:%M")):
            continue
        out.append({"title": f"{r.get('company', '')} {r.get('kind', '')}".strip(),
                    "start": policy.shift_clamped(day, start, -MARGIN_MIN),
                    "end": policy.shift_clamped(day, end, MARGIN_MIN),
                    "source": "claude", "id": r.get("id")})
    return out
