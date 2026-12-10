"""📷 カメラを開かない時間帯（授業・面接などの前後・カメラ停止の習慣・特例）の計算（読むだけ）。

presence_api（ワーカーへの「いま監視すべきか」・画面のまとめ）と services/counting（数えなかった分の理由の内訳）が
同じ時間帯を使うよう、ここだけで計算する（2026-12-01 に presence_api から移した。中身は変えていない）。
- 授業：時間割の「大学」（休講を除く）＋ Googleカレンダーの予定名に CLASS_KEYWORDS を含むもの
- カメラ停止：camera_off の習慣の時間帯、面接などの予定（policy.EXEMPT_KINDS）の前後 CAMERA_OFF_MARGIN_MIN 分
- 特例：services/gate.exemption_windows（AI 審査の申請・24時間前に作成した面接などの予定）
この時間帯はカメラを開かないので、1分の判定は N（数えない）になる。制限はその間外れている
"""
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import crud, life_days, models, policy
from . import gate, google_events, habit_options, quota

logger = logging.getLogger(__name__)

CLASS_KEYWORDS = ("【大学】", "大学")   # Googleカレンダーの予定名でこれを含むものは授業扱い
# 💼 面接などの予定（Google＋アプリの単発予定）の前後はカメラを強制オフ（面接アプリに影響させない。2026-11-03）
CAMERA_OFF_MARGIN_MIN = 60


def google_timed_events(db: Session, day: str) -> list[dict]:
    """その日の Google の予定のうち時刻のあるもの（Google 連携が未設定・一時的な失敗は「予定なし」）。
    シートの写しが作った締切（印が T…）は入れない：締切は終日で、もともと対象外。人が時刻つきに直したときに、
    その前後の勉強が数えられなくならないように（2026-12-03 依頼者の決定 3。予定タブの行（E…）は今までどおり入れる：
    本物の面接の最中にカメラを開かないため）"""
    try:
        return [g for g in google_events.google_events_for(db, day) or []
                if not g.get("allday") and not str(g.get("sheetId") or "").startswith("T")]
    except Exception:
        logger.exception("Google の予定を読めません（%s）。予定なしとして扱います", day)
        return []


def class_blocks(db: Session, day: str) -> list[dict]:
    """その日の授業の時間帯（時間割の「大学」＋ Googleカレンダーの【大学】。休講は除く）"""
    out = [{"start": b["start"], "end": b["end"], "title": b["title"], "source": "timetable"}
           for b in life_days.blocks_for(db, day, "大学") if not b["cancelled"]]
    for g in google_timed_events(db, day):
        if not g.get("start") or not g.get("end"):
            continue
        if any(k in str(g.get("title") or "") for k in CLASS_KEYWORDS):
            out.append({"start": g["start"], "end": g["end"], "title": g.get("title") or "", "source": "google"})
    return sorted(out, key=lambda x: x["start"])


def _app_events(db: Session, day: str) -> list[dict]:
    """アプリの単発予定（life_events）のその日の分"""
    rows = db.execute(select(models.LifeEvent).where(models.LifeEvent.date == day)
                      .order_by(models.LifeEvent.start)).scalars().all()
    return [{"title": r.title or "", "start": r.start, "end": r.end} for r in rows]


def camera_off_windows(db: Session, day: str) -> list[dict]:
    """カメラを強制オフにする時間帯 [{start, end, title, source}]（2026-11-03）：
    1. camera_off=True の習慣（AI面接の練習など）の時間帯
    2. 面接などの予定（名前に policy.EXEMPT_KINDS を含む。Google＋アプリの単発予定）の前後 CAMERA_OFF_MARGIN_MIN 分
       ※ こちらは「24時間前に作成」の条件を付けない（カメラを止めるだけ。その間のタイマーの分は数えない）"""
    s = crud.get_all_settings(db)
    out = []
    for it in quota.habits_for_date(db, day):
        start, end = policy.norm_hm(it.start), policy.norm_hm(it.end)
        if start and end and habit_options.habit_option(s, it, day).get("camera_off"):
            out.append({"start": start, "end": end, "title": it.title, "source": "habit"})
    events = _app_events(db, day)
    events += [{"title": str(g.get("title") or ""), "start": g.get("start"), "end": g.get("end")}
               for g in google_timed_events(db, day)]
    for ev in events:
        start, end = policy.norm_hm(ev["start"]), policy.norm_hm(ev["end"])
        if not start or not end:
            continue
        if policy.is_exempt_kind(ev["title"]):
            # 前後の余白はその日の中で止める（面接などの特例と同じ policy.shift_clamped）
            out.append({"start": policy.shift_clamped(day, start, -CAMERA_OFF_MARGIN_MIN),
                        "end": policy.shift_clamped(day, end, CAMERA_OFF_MARGIN_MIN),
                        "title": ev["title"], "source": "event"})
    return sorted(out, key=lambda x: x["start"])


def no_camera_windows(db: Session, day: str) -> list[dict]:
    """その日の、カメラを開かない時間帯すべて（カメラ停止・特例・授業）[{start, end, title, source}]。
    数えなかった分の理由の内訳（services/counting）で、記録の無い分（N）を「カメラ停止」と「カメラが使えない」に分けるのに使う"""
    out = list(camera_off_windows(db, day))
    out += [{**w, "source": "exempt"} for w in gate.exemption_windows(db, day)]
    out += [{**c, "source": "class"} for c in class_blocks(db, day)]
    return out


def in_any(hm: str, windows: list[dict]) -> bool:
    """"HH:MM" がどれかの時間帯の中か（presence_api.monitor_state と同じ policy.in_window で判定）"""
    for w in windows:
        start, end = policy.norm_hm(w.get("start")), policy.norm_hm(w.get("end"))
        if start and end and policy.in_window(hm, start, end):
            return True
    return False
