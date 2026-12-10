"""☀️ 今日のブリーフィング（ホーム最上部の「今日の一枚」）・AI の今日のプラン・週間予定のコピペ用テキスト。

AI は ai_client、月あたりの額は money_core。GET の API は読むだけ（DB に書かない）。
"""
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ai_client, clock, crud, jobs_api, models
from .database import get_db
from .money_core import monthly_amount
from .life_assignments import due_items, tag_icon
from .life_days import HABIT_CAT, day_info, day_infos
from .life_habits import habit_blocks_for
from .life_days import blocks_between, blocks_for
from .services import quota, sheet_view

router = APIRouter()


# ---------- ☀️ 今日のブリーフィング（ホーム最上部の「今日の一枚」） ----------
@router.get("/api/briefing")
def briefing(db: Session = Depends(get_db)):
    """今日の授業・予定・期限が近い課題・直近の就活日程・勉強・お金を1回でまとめて返す（読むだけ）"""
    now = clock.now()
    today = now.date()
    t = today.isoformat()
    info = day_info(db, t)

    # 🎓 今日の授業（実効曜日・休講を反映）＋今日の全時間割（「いまの予定」表示用）
    timetable = sorted(
        [{"start": b["start"], "end": b["end"], "title": b["title"],
          "category": b["category"], "room": b["room"]}
         for b in blocks_for(db, t) if not b["cancelled"]]
        + [{"start": h["start"], "end": h["end"], "title": h["title"],
            "category": HABIT_CAT, "room": ""} for h in habit_blocks_for(db, t)],
        key=lambda x: x["start"],
    )
    classes = [b for b in timetable if b["category"] == "大学"]

    # 📌 今日の単発予定（done＝ホームでチェックできる）
    events = [
        {"id": e.id, "start": e.start, "end": e.end, "title": e.title,
         "done": bool(e.done)}
        for e in db.execute(
            select(models.LifeEvent).where(models.LifeEvent.date == t)
            .order_by(models.LifeEvent.start)
        ).scalars().all()
    ]

    # 🎲 期限3日以内の未完了ルーレット項目（期限つきのみ）
    limit = (today + timedelta(days=3)).isoformat()
    assignments = []
    for a in due_items(db, end=limit):
        days_left = clock.days_until(a.due_date, today)
        assignments.append({"id": a.id, "title": a.title, "due": a.due_date,
                            "progress": a.progress, "daysLeft": 0 if days_left is None else days_left,
                            "note": a.note or "", "category": a.category or "その他",
                            "focus": bool(a.focus), "enabled": bool(a.enabled),
                            "source": a.source or "manual"})

    # 💼 7日以内の就活日程＋被り件数
    jobs = sorted(
        jobs_api.events_between(db, t, (today + timedelta(days=7)).isoformat()),
        key=lambda j: (j["date"], j.get("start") or ""),
    )
    conflicts = len(jobs_api.find_conflicts(db))

    # ⏱ 勉強（今日ここまで／昨日／目標）
    st = crud.state_view(db, now)
    y = (today - timedelta(days=1)).isoformat()
    yesterday_min = crud.study_minutes(db, y)

    # 💰 今月の支出と残り（仕送り比）・今日の支出
    #    マネータブの「今月の収支」と同じ定義：残り = 仕送り −（今月の通常支出 ＋ 固定費・サブスクの月あたり合計）
    settings = crud.get_all_settings(db)
    allowance = settings.get("money_allowance")
    ym = t[:7]
    month_spent = 0.0
    today_spent = 0.0
    for e in db.execute(
        select(models.MoneyEntry)
        .where(models.MoneyEntry.kind == "spend",
               models.MoneyEntry.date.like(f"{ym}%"))
    ).scalars().all():
        month_spent += float(e.amount or 0)
        if e.date == t:
            today_spent += float(e.amount or 0)
    subs_monthly = 0.0  # 固定費・サブスクの月あたり（money_core.monthly_amount。frontend logic.js の monthlyOf と同じ計算）
    for e in db.execute(
        select(models.MoneyEntry).where(models.MoneyEntry.kind == "sub")
    ).scalars().all():
        subs_monthly += monthly_amount(e.kind, float(e.amount or 0), e.plan_months)

    # 🔴 今日の必須（todo_items kind=must）。mustdo は互換用に「未完了のタイトル」
    td = quota.todo_today(db, now, settings)
    must = td["must"]
    mustdo = [m["title"] for m in must if not m["checked"]]

    # 🤖 AIが作った今日のプラン（今日の分があれば返す）
    plan = settings.get("ai_day_plan") or {}
    ai_plan = plan.get("text") if plan.get("date") == t else None

    cal_google, cal_sheet = sheet_view.calendar_for(db, t)
    return {
        "date": t,
        "is_holiday": info["is_holiday"],
        "holiday_name": info["holiday_name"],
        "overridden": info["effective_weekday"] != info["weekday"],
        "classes": classes,
        "timetable": timetable,  # 今日の全時間割（生活・習慣なども含む。「いまの予定」表示用）
        "mustdo": mustdo,
        "must": must,                    # [{id,title,checked,level,at}]
        "todo_habits": td["habits"],     # 今日の習慣の状態
        "todo_periodic": td["periodic"],
        "tasks_done": td["tasks_done"],
        "ai_plan": ai_plan,
        "events": events,
        # Googleメインカレンダーの今日の予定（表示専用。シートから写したものは除く）と、シートの予定・締切（2026-12-03）
        "google": cal_google,
        "sheet": cal_sheet,
        "assignments": assignments,
        "jobs": jobs[:5],
        "job_conflicts": conflicts,
        "study": {
            "today_min": st["study_time_total"],
            "yesterday_min": yesterday_min,
            "target_min": st["target_value"],
        },
        "money": {
            "allowance": allowance,
            "month_spent": round(month_spent),
            "subs_monthly": round(subs_monthly),
            "remaining": (round(float(allowance) - month_spent - subs_monthly)
                          if allowance not in (None, "") else None),
            "today_spent": round(today_spent),
        },
    }


# ---------- 📋 週間予定＋残課題のコピペ用テキスト ----------
@router.get("/api/export/week_text")
def export_week_text(db: Session = Depends(get_db)):
    """今日から7日分の予定と未完了課題を、そのまま貼れるテキストにして返す"""
    today = clock.today()
    last = (today + timedelta(days=6)).isoformat()
    infos = day_infos(db, today.isoformat(), last)
    classes_by_day = blocks_between(db, today.isoformat(), last, "大学", infos)
    lines = [f"■ 週間予定（{today.isoformat()} から7日間）"]
    for i in range(7):
        d = today + timedelta(days=i)
        ds = d.isoformat()
        info = infos[ds]
        head = f"{d.month}/{d.day}（{clock.WEEKDAY_JA[d.weekday()]}）"
        if info["holiday_name"]:
            head += f" 🎌{info['holiday_name']}"
        day_lines = []
        # 授業（実効曜日・休講反映）
        classes = [b for b in classes_by_day[ds] if not b["cancelled"]]
        if classes:
            day_lines.append("  授業: " + "、".join(
                f"{b['start']} {b['title']}" for b in classes))
        for ev in db.execute(
            select(models.LifeEvent).where(models.LifeEvent.date == ds)
            .order_by(models.LifeEvent.start)
        ).scalars().all():
            day_lines.append(f"  予定: {ev.start}〜{ev.end} {ev.title}"
                             + (f"（{ev.note}）" if (ev.note or "").strip() else ""))
        for je in jobs_api.events_between(db, ds, ds):
            choice = f"（第{je['choice']}希望）" if je.get("choice") else ""
            day_lines.append(f"  就活: {je.get('company', '')} {je['label']}{choice}".rstrip())
        lines.append(head + ("" if day_lines else "  予定なし"))
        lines.extend(day_lines)

    undone = due_items(db)
    lines.append("")
    lines.append(f"■ 期限のある項目（{len(undone)}件）")
    for a in undone:
        lines.append(f"・{tag_icon(a.category)} {a.title}"
                     f"｜期限 {a.due_date}｜進捗 {a.progress}%")
    if not undone:
        lines.append("なし 🎉")
    return {"text": "\n".join(lines)}


# ---------- 🤖 AIが今日の行動プランを作る ----------
@router.post("/api/briefing/ai_plan")
def briefing_ai_plan(db: Session = Depends(get_db)):
    """ブリーフィングの内容を AI（ai_client.call_ai。今は Gemini）に渡し、今日の行動プラン（短い文章）を作る。
    予定・項目の名前には外（Google・Notion・スマホ）から来た文字が入るので、状況は untrusted として区切って渡す
    （その中の文で AI への指示を書き換えられないように）。

    マネータブで設定済みのAPIキーを使う（未設定なら400）。
    結果は settings の ai_day_plan に保存され、ホーム表示と
    Googleカレンダーの「📌 やること」イベントにも載る。
    """
    b = briefing(db)

    lines = []
    if b["mustdo"]:
        lines.append("【今日の必須（未完了）】" + "、".join(b["mustdo"][:8]))
    if b["assignments"]:
        lines.append("【期限が近い課題】" + "、".join(
            f"{a['title']}（あと{a['daysLeft']}日・{a['progress']}%）"
            for a in b["assignments"][:8]))
    if b["classes"]:
        lines.append("【今日の授業】" + "、".join(
            f"{c['start']} {c['title']}" for c in b["classes"]))
    if b["events"]:
        lines.append("【今日の予定】" + "、".join(
            f"{e['start']} {e['title']}" for e in b["events"]))
    if b["jobs"]:
        lines.append("【直近の就活】" + "、".join(
            f"{j['date'][5:]} {j.get('company', '')} {j['label']}".strip()
            for j in b["jobs"][:5]))
    st = b["study"]
    lines.append(f"【勉強】今日ここまで{st['today_min']}分／目標{st['target_min']}分"
                 f"（昨日{st['yesterday_min']}分）")
    if b["is_holiday"]:
        lines.append(f"【今日】祝日（{b['holiday_name']}）")

    system_text = (
        "あなたは大学生の学習コーチです。渡された今日の状況から、"
        "今日の行動プランを日本語で作ってください。"
        "・優先順位が分かる番号付きの箇条書きで4〜7行"
        "・授業や予定の合間のどの時間帯に何をやるかまで具体的に"
        "・最後に一言だけ励ましを添える"
        "・全体で350字以内。前置きや復唱はしない"
    )
    text = ai_client.call_ai(db, system_text, "今日の状況は下のデータのとおりです。これをもとに今日の行動プランを作ってください。",
                             max_tokens=600, untrusted="\n".join(lines))
    today = clock.today_str()
    crud.set_setting(db, "ai_day_plan", {"date": today, "text": text})
    db.commit()
    return {"ok": True, "date": today, "text": text}
