"""やること（todo_items / todo_completions）と、その日のノルマ（解放条件）の判定。

種類:
- must     … 今日の必須。date を持ち、その日限り（翌日へ繰り越さない）
- habit    … 毎日の習慣。weekdays（"0,1,...,6"）と時刻。解放条件に含む
- periodic … 週単位・不定期。every_days（0=不定期）。記録のみ

完了記録は todo_completions（item_id × date、level=full/min）。作るのは mark_done だけ。
解放条件を満たすのは full だけ（min＝着手は表示だけ。2026-11-08 依頼者の決定で強めた）。

「その日のノルマが終わったか」の判定は quota_status（quota_status_range）だけで行う。
解放判定（services.gate）・今日の一覧（todo_today）・制限中の変更の拒否（deny_if_locked）・最近の傾向（life_stats）は
すべてこれを使う。

習慣の完了のルール（制限の意味を変えない）:
- 習慣はチェック（自己申告）では完了にならない。PC のタイマー（小窓・アプリの集中モード）の今日の計測の合計
  （habit_minutes_on。何回に分けてもよい。スマホの記録は数えない）が規定時間（habit_need_minutes）以上になった時点で完了
  （5分以上なら着手＝表示だけ）。
- 在席の確かめ（2026-11-10 依頼者の決定）：ふつうの習慣で数えるのは、タイマーの分のうちカメラで席にいた分
  （activity_log.credited_minutes。services/presence）。画角外・カメラ停止・記録だけの習慣（habit_options.timer_only）は
  タイマーの分のまま。カメラだけ（タイマーなし）で完了にする道は無くした
- 「記録だけ」の習慣（habit_options の record_only）は解放条件に入れず、チェックで完了にできる

制限中は「解放条件を減らす変更」をさせない（2026-11-06）：必須・習慣は解放条件そのもの。
制限中に消す／無効にする／短くすると、AI 審査を通さずに解除できてしまう。
追加・名前の変更・時間を延ばす変更はいつでもできる。今日のノルマが全部終わっていれば自由に変えられる。
"""
from datetime import date as date_cls, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import clock, crud, models, policy, textnorm
from . import habit_options, presence

KINDS = (models.KIND_MUST, models.KIND_HABIT, models.KIND_PERIODIC)
MIN_ACTION_MINUTES = 5          # これ以上やれば「5分だけ着手」扱い（表示だけ。解放条件は満たさない）
DEFAULT_HABIT_MINUTES = 25      # 時間帯の無い習慣の規定時間（分）


def weekday_set(item: models.TodoItem) -> set:
    return {int(x) for x in (item.weekdays or "").split(",") if x.strip().isdigit()}


def join_weekdays(weekdays) -> str:
    """曜日（0=月〜6=日）の集まり → "0,2,4"（重複なし・昇順）"""
    return ",".join(str(x) for x in sorted({int(w) for w in weekdays}))


def habit_weekday(date_str: str) -> int:
    """習慣に使う曜日＝暦どおりの曜日（2026-11-03 依頼者の決定：祝日は「授業のない平日」。
    祝日・振替授業（月曜時間割など）で変わるのは授業の時間割だけで、筋トレ・AI面接などの習慣は変えない）"""
    return date_cls.fromisoformat(date_str).weekday()


def habit_due_on(item: models.TodoItem, day: str) -> bool:
    """その習慣がその日に実施予定か（暦どおりの曜日・登録日より前の日は対象外）"""
    return habit_weekday(day) in weekday_set(item) and day >= (item.created or "")[:10]


def completions_on(db: Session, date_str: str) -> dict[int, models.TodoCompletion]:
    return {
        c.item_id: c for c in db.execute(
            select(models.TodoCompletion).where(models.TodoCompletion.date == date_str)
        ).scalars().all()
    }


def completion(db: Session, item_id: int, day: str) -> models.TodoCompletion | None:
    """その項目のその日の完了記録（なければ None）"""
    return db.execute(
        select(models.TodoCompletion).where(models.TodoCompletion.item_id == item_id,
                                            models.TodoCompletion.date == day)
    ).scalars().first()


def mark_done(db: Session, item_id: int, day: str, level: str, at: str | None = None) -> None:
    """完了にする（完了記録を作る唯一の場所）。記録がなければ作り（同じ一括処理内で2回来ても二重にならないよう
    flush）、着手（min）だった記録は full に格上げする（full を min に下げることはしない）。commit は呼び出し側"""
    row = completion(db, item_id, day)
    if row is None:
        db.add(models.TodoCompletion(item_id=item_id, date=day, at=at or clock.hm(), level=level))
        db.flush()
    elif row.level != "full" and level == "full":
        row.level = "full"


def habit_items(db: Session) -> list:
    """有効な習慣（todo_items kind=habit）を時刻・sort 順で"""
    return db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_HABIT,
                                      models.TodoItem.enabled == True)  # noqa: E712
        .order_by(models.TodoItem.start, models.TodoItem.sort, models.TodoItem.id)
    ).scalars().all()


def habits_for_date(db: Session, date_str: str) -> list:
    """その日（暦どおりの曜日）に実施予定の習慣（登録日より前の日は対象外）"""
    return [it for it in habit_items(db) if habit_due_on(it, date_str)]


def must_items_for_date(db: Session, date_str: str) -> list:
    return db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_MUST,
                                      models.TodoItem.date == date_str,
                                      models.TodoItem.enabled == True)  # noqa: E712
        .order_by(models.TodoItem.sort, models.TodoItem.id)
    ).scalars().all()


def habit_duration_minutes(item: models.TodoItem) -> int:
    """習慣の時間帯の長さ（分）。policy.span_minutes（日またぎ可・開始＝終了は24時間）。
    時刻が無い/不正なら DEFAULT_HABIT_MINUTES"""
    return policy.span_minutes(item.start, item.end) or DEFAULT_HABIT_MINUTES


def habit_need_minutes(db_or_settings, item: models.TodoItem, day: str | None = None) -> int:
    """タイマーでその習慣を完了にするのに必要な分数。
    既定は時間帯の長さ。画角外の習慣（筋トレ等。settings habit_options で off_camera=True）は
    依頼者が決めた最低時間（min_minutes。10分以上・時間帯の長さ以下）。F22（2026-11-01 夜）で追加。
    db_or_settings は Session か、読み込み済みの settings の dict"""
    need = habit_duration_minutes(item)
    opt = habit_options.habit_option(db_or_settings, item, day)
    if opt.get("off_camera") and int(opt.get("min_minutes") or 0) > 0:
        need = min(need, max(habit_options.OFF_CAMERA_MIN_FLOOR, int(opt["min_minutes"])))
    return need


def _habit_row(it: models.TodoItem, c: models.TodoCompletion | None, record_only: bool, need: int) -> dict:
    """その日の習慣の1行。done＝解放条件として終わったか＝通常完了（full）だけ。
    着手（min）は解放条件を満たさない（2026-11-08 依頼者の決定。「2日続けて未完了なら着手不可」の決まりは
    意味が無くなったので消した）"""
    checked = c is not None
    done = checked and c.level == "full"
    return {"id": it.id, "title": it.title, "start": it.start, "end": it.end,
            "checked": checked, "level": c.level if c else "", "at": c.at if c else "",
            "done": done, "minAction": it.min_action or "",
            "record_only": record_only,
            "need_minutes": need}   # タイマーで完了に必要な分数（habit_need_minutes。小窓が表示に使う）


def _must_status_row(it: models.TodoItem, c: models.TodoCompletion | None) -> dict:
    return {"id": it.id, "title": it.title, "checked": c is not None,
            "level": c.level if c else "", "at": c.at if c else "",
            "tag": it.tag or "", "due": it.due_date or "", "asg_id": it.asg_id}


def quota_status_range(db: Session, start: str, end: str, settings: dict | None = None) -> dict[str, dict]:
    """start〜end（両端を含む）の各日の「ノルマ（必須＋その日の習慣）が終わったか」。まとめて読む（日数ぶん問い合わせない）。
    戻り値 {日付: {"date", "done", "has_items", "must": [...], "habits": [...], "remaining": [...]}}
    - done：必須がすべて完了 かつ 解放条件に入る習慣（記録だけの習慣を除く）がすべて done
    - 習慣の done は通常完了（full）だけ。着手（min）では done にならない
    - has_items：必須か、解放条件に入る習慣が1つでもあるか（無い日の done は True）"""
    settings = crud.get_all_settings(db) if settings is None else settings
    d0, d1 = date_cls.fromisoformat(start), date_cls.fromisoformat(end)
    musts = db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_MUST,
                                      models.TodoItem.enabled == True,  # noqa: E712
                                      models.TodoItem.date >= start, models.TodoItem.date <= end)
        .order_by(models.TodoItem.sort, models.TodoItem.id)
    ).scalars().all()
    habits = db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_HABIT,
                                      models.TodoItem.enabled == True)  # noqa: E712
        .order_by(models.TodoItem.sort, models.TodoItem.id)
    ).scalars().all()
    comp: dict[tuple[str, int], models.TodoCompletion] = {
        (c.date, c.item_id): c for c in db.execute(
            select(models.TodoCompletion).where(models.TodoCompletion.date >= start,
                                                models.TodoCompletion.date <= end)
        ).scalars().all()
    }

    out = {}
    d = d0
    while d <= d1:
        day = d.isoformat()
        must_rows = [_must_status_row(it, comp.get((day, it.id))) for it in musts if it.date == day]
        habit_rows = [
            _habit_row(it, comp.get((day, it.id)),
                       habit_options.is_record_only(settings, it, day),
                       habit_need_minutes(settings, it, day))
            for it in habits if habit_due_on(it, day)]
        gate_habits = [h for h in habit_rows if not h["record_only"]]   # 記録だけの習慣は解放条件に入れない
        out[day] = {
            "date": day,
            "done": all(m["checked"] for m in must_rows) and all(h["done"] for h in gate_habits),
            "has_items": bool(must_rows or gate_habits),
            "must": must_rows, "habits": habit_rows,
            "remaining": [m["title"] for m in must_rows if not m["checked"]]
                         + [h["title"] for h in gate_habits if not h["done"]],
        }
        d += timedelta(days=1)
    return out


def quota_status(db: Session, day: str | None = None, settings: dict | None = None) -> dict:
    """その日（既定は今日）のノルマの状態（quota_status_range の1日分）"""
    day = day or clock.today_str()
    return quota_status_range(db, day, day, settings)[day]


def _periodic_rows(db: Session, today: date_cls, comp_today: dict) -> list[dict]:
    """週単位・不定期の一覧（最後にやった日からの日数・やる時期か）。最後にやった日はまとめて1回で読む"""
    items = db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_PERIODIC,
                                      models.TodoItem.enabled == True)  # noqa: E712
        .order_by(models.TodoItem.sort, models.TodoItem.id)
    ).scalars().all()
    if not items:
        return []
    last_by_item = dict(db.execute(
        select(models.TodoCompletion.item_id, func.max(models.TodoCompletion.date))
        .where(models.TodoCompletion.item_id.in_([it.id for it in items]))
        .group_by(models.TodoCompletion.item_id)
    ).all())
    out = []
    for it in items:
        last = last_by_item.get(it.id) or ""
        last_d = clock.parse_date(last)
        days_since = (today - last_d).days if last_d else None
        every = int(it.every_days or 0)
        out.append({"id": it.id, "title": it.title, "everyDays": every,
                    "lastDone": last, "daysSince": days_since,
                    "due": bool(every > 0 and (days_since is None or days_since >= every)),
                    "checkedToday": it.id in comp_today})
    return out


PHONE_PREFIXES = ("📱 ", "📱")   # スマホから始めた計測の名前の頭
PHONE_BGM = "スマホ"              # iPhone のタイマーの記録の印（phone_inbox._import_study）。習慣の計測には数えない


def strip_phone_prefix(title: str) -> str:
    name = (title or "").strip()
    for prefix in PHONE_PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix):].strip()
    return name


def is_phone_title(title: str) -> bool:
    """スマホから始めた計測の名前（先頭に 📱）か。この記録は習慣の計測に数えない（2026-11-09 依頼者の決定 B）"""
    return (title or "").strip().startswith(PHONE_PREFIXES)


def gate_habit_titles(db: Session, day: str, settings: dict | None = None) -> set[str]:
    """その日の、解放の条件に入る習慣の名前（記録だけの習慣は除く）。
    この名前のタイマーはスマホ（Tailscale のスマホのホーム・Apps Script のスマホのページ）から始められない
    （2026-11-09 依頼者の決定 B：習慣は PC の前で始める）"""
    settings = settings if settings is not None else crud.get_all_settings(db)
    return {it.title for it in habits_for_date(db, day)
            if not habit_options.is_record_only(settings, it, day)}


KEY_RENAMES = "habit_renames"   # 今日、名前を変えた習慣 {"date": 日付, "map": {古い名前: 新しい名前}}（表は増やさない）


KIND_LABEL = {models.KIND_HABIT: "習慣", models.KIND_MUST: "必須", models.KIND_PERIODIC: "週単位のやること"}


def name_key(title: str) -> str:
    """名前の比べ方：前後の空白・空白の連続・全角半角・大文字小文字の違いをそろえる（textnorm.dedup_text）"""
    return textnorm.dedup_text(title)


def title_conflict(db: Session, title: str, kind: str, item_id: int | None = None, must_date: str | None = None,
                   day: str | None = None) -> str:
    """その名前が別のやることとぶつかるか（2026-12-01 点検：同じ名前の習慣で、同じ計測の分を2つの完了に使えた）。
    比べる相手：習慣はすべて（無効のものも。有効に戻したときに同じ名前が2つにならないように）・
    週単位のやること（有効なもの）・その日（必須はその日付、ほかは今日）の有効な必須。ぶつかれば理由の文、無ければ空"""
    key = name_key(title)
    if not key:
        return ""
    day = day or clock.today_str()
    rows = db.execute(select(models.TodoItem)).scalars().all()
    for it in rows:
        if item_id is not None and it.id == item_id:
            continue
        if it.kind == models.KIND_MUST and (not it.enabled or it.date != (must_date or day)):
            continue
        if it.kind == models.KIND_PERIODIC and not it.enabled:
            continue
        if name_key(it.title) == key:
            return (f"「{it.title}」と同じ名前の{KIND_LABEL.get(it.kind, 'やること')}があります。別の名前にしてください"
                    "（同じ名前だと、同じ計測の分が2つに数えられてしまうため）")
    return ""


def habit_logs_named(db: Session, title: str, day: str | None = None) -> bool:
    """今日、その名前（空白・全角半角をそろえて）の PC のタイマーの勉強の記録があるか"""
    day = day or clock.today_str()
    key = name_key(title)
    return any(name_key(n) == key for n in habit_minutes_on(db, day))


def note_habit_rename(db: Session, item: models.TodoItem, old: str, new: str, day: str | None = None) -> int:
    """習慣の名前を変えた（2026-12-01：計測中に名前を変えると、古い名前の記録が新しい習慣に数えられなかった）。
    今日の古い名前の PC のタイマーの記録を新しい名前に付け替え、計測中の小窓が古い名前で記録してきても
    新しい名前で書けるよう、今日だけの付け替えの表を残す（settings。表は増やさない）。付け替えた記録の数を返す。
    commit は呼び出し側"""
    day = day or clock.today_str()
    old, new = (old or "").strip(), (new or "").strip()
    if item.kind != models.KIND_HABIT or not old or not new or old == new:
        return 0
    # 名前がほかのやることとぶつかる・今日もう完了している習慣：記録を付け替えない（同じ分を2つの完了に使わせない。
    # 完了は項目の番号で残っている）
    if title_conflict(db, new, item.kind, item_id=item.id, day=day):
        return 0
    done = completion(db, item.id, day)
    if done is not None and done.level == "full":
        return 0
    nxt = (date_cls.fromisoformat(day) + timedelta(days=1)).isoformat()
    rows = db.execute(select(models.ActivityLog).where(
        models.ActivityLog.date >= day, models.ActivityLog.date < nxt, models.ActivityLog.content == old,
        models.ActivityLog.category.like("%勉強%"))).scalars().all()
    for r in rows:
        r.content = new
    raw = crud.get_setting(db, KEY_RENAMES)
    m = dict(raw.get("map") or {}) if isinstance(raw, dict) and raw.get("date") == day else {}
    m = {k: (new if v == old else v) for k, v in m.items()}   # 2回目の変更：前の古い名前も新しい名前へ
    m[old] = new
    crud.set_setting(db, KEY_RENAMES, {"date": day, "map": m})
    return len(rows)


def resolve_habit_title(db: Session, title: str, day: str | None = None) -> str:
    """今日名前を変えた習慣の古い名前なら新しい名前（その名前の習慣が今日も無いときだけ）。ほかはそのまま"""
    name = (title or "").strip()
    raw = crud.get_setting(db, KEY_RENAMES)
    day = day or clock.today_str()
    if not name or not isinstance(raw, dict) or raw.get("date") != day:
        return title
    new = (raw.get("map") or {}).get(name)
    if not new:
        return title
    titles = {it.title for it in habits_for_date(db, day)}
    return new if name not in titles and new in titles else title


def habit_minutes_on(db: Session, day: str, credited: bool = False) -> dict[str, int]:
    """その日に PC のタイマーで計測した「勉強」の記録の分数を名前ごとに合計する {名前: 分}（読むだけ）。
    credited=True なら、そのうちカメラで席にいた分（数える分。crud.counted_minutes_col）の合計。
    習慣の完了の判定（auto_complete_habit_by_study）と表示（done_minutes）の両方がこれを使う。
    iPhone のタイマーの記録（bgm＝スマホ）と、スマホから始めた計測（名前の先頭に 📱）は数えない
    （習慣は PC の前で始めた PC のタイマーでだけ完了にする決まり。2026-11-09 依頼者の決定 B で 📱 も外した）。
    0時をまたいだ計測は record_session が日ごとに分けて書くので、前日分は数えない"""
    nxt = (date_cls.fromisoformat(day) + timedelta(days=1)).isoformat()
    rows = db.execute(
        select(models.ActivityLog.content,
               func.sum(crud.counted_minutes_col() if credited else models.ActivityLog.minutes))
        .where(models.ActivityLog.date >= day, models.ActivityLog.date < nxt,
               models.ActivityLog.category.like("%勉強%"),
               func.coalesce(models.ActivityLog.bgm, "") != PHONE_BGM)
        .group_by(models.ActivityLog.content)
    ).all()
    out: dict[str, int] = {}
    for content, minutes in rows:
        if is_phone_title(content):
            continue
        name = (content or "").strip()
        out[name] = out.get(name, 0) + int(minutes or 0)
    return out


def todo_today(db: Session, now: datetime | None = None, settings: dict | None = None) -> dict:
    """今日のやること一覧（must / habit / periodic）と完了状態、解放判定に使う tasks_done（読むだけ）。
    習慣の行には done_minutes（完了に数える今日の分：ふつうの習慣はタイマーの分のうち席にいた分、
    timer_only の習慣はタイマーの分）・measured_minutes（タイマーで計測した分）・timer_only を付ける"""
    now = now or clock.now()
    t = clock.today_str(now)
    settings = crud.get_all_settings(db) if settings is None else settings
    q = quota_status(db, t, settings)
    measured = habit_minutes_on(db, t) if q["habits"] else {}
    credited = habit_minutes_on(db, t, credited=True) if q["habits"] else {}
    items = {it.id: it for it in habits_for_date(db, t)} if q["habits"] else {}
    habits = []
    for h in q["habits"]:
        it = items.get(h["id"])
        only = bool(it is not None and habit_options.timer_only(settings, it, t))
        habits.append(dict(h, timer_only=only, measured_minutes=measured.get(h["title"], 0),
                           done_minutes=(measured if only else credited).get(h["title"], 0)))
    return {"date": t, "must": q["must"], "habits": habits,
            "periodic": _periodic_rows(db, now.date(), completions_on(db, t)),
            "tasks_done": q["done"], "remaining": q["remaining"]}


def must_unfinished_titles(db: Session, day: str | None = None) -> list[str]:
    """その日（既定は今日）の必須のうち未完了のタイトル（ルーレットの勉強抽選・小窓・GCal用）"""
    t = day or clock.today_str()
    comp = completions_on(db, t)
    return [m.title for m in must_items_for_date(db, t) if m.id not in comp]


def auto_complete_habit_by_study(db: Session, title: str, pending_minutes: int = 0,
                                 now: datetime | None = None, pending_credited: int | None = None) -> str:
    """PC のタイマーで今日の習慣を「規定時間」やったら自動で完了にする（2026-11-08 依頼者の決定：今日の合計で判定）。
    合計＝今日すでに書いた PC のタイマーの記録（habit_minutes_on。flush 済みのものを含む）＋ pending_minutes
    （まだ記録になっていない、計測中の今日の0時以降の分。小窓が動いている間の判定用。記録を書いた直後は 0）。
    ふつうの習慣は、記録・計測中の分とも「カメラで席にいた分」だけを数える（2026-11-10。記録は credited_minutes、
    計測中の分は pending_credited。渡されなければ、本番の日は 0＝数えない側・在席判定がオフ・試運転の日は pending_minutes）。
    timer_only の習慣はタイマーの分のまま。
    規定時間＝その習慣の時間帯の長さ（画角外の習慣は最低時間。habit_need_minutes）。
    合計がそれ未満でも5分以上なら着手（min。表示だけで解放条件は満たさない）。
    返り値: "full" / "min" / ""（対象外）。commit は呼び出し側"""
    t = clock.today_str(now)
    if is_phone_title(title):
        return ""   # スマホから始めた計測では習慣を完了にしない（決定 B）
    name = resolve_habit_title(db, title, t).strip()   # 計測中に名前を変えた習慣
    settings = crud.get_all_settings(db)
    for it in habits_for_date(db, t):
        if it.title != name:
            continue
        need = habit_need_minutes(settings, it, t)
        if habit_options.timer_only(settings, it, t):
            total = habit_minutes_on(db, t).get(name, 0) + max(0, int(pending_minutes or 0))
        else:
            if pending_credited is None:   # 在席判定がオフ・試運転の日は計測した分のまま、本番なら渡されなければ数えない
                pending_credited = pending_minutes if not presence.gating_on(settings, t) else 0
            total = habit_minutes_on(db, t, credited=True).get(name, 0) + max(0, int(pending_credited or 0))
        if total >= need:
            level = "full"
        elif total >= MIN_ACTION_MINUTES:
            level = "min"
        else:
            return ""
        mark_done(db, it.id, t, level, at=clock.hm(now))
        return level
    return ""


def complete_by_title(db: Session, title: str, level: str = "full", day: str | None = None) -> bool:
    """タイトル一致で「その日（既定は今日）の必須」を完了にする（振り返り「消す」用。commit は呼び出し側）。
    習慣（habit）は対象にしない：習慣の完了は PC のタイマーで時間帯の長さ以上やったときだけ
    （同じ名前の必須と習慣があると、自己申告で習慣が完了になる抜け道だったため。2026-11-06）"""
    t = day or clock.today_str()
    hit = False
    for it in must_items_for_date(db, t):
        if it.title == title:
            mark_done(db, it.id, t, level)
            hit = True
    return hit


# 必須・習慣は解放条件そのもの。制限中に消す／無効にする／短くすると、AI 審査を通さずに解除できてしまう。
# 追加・名前の変更・時間を延ばす変更はいつでもできる。今日のノルマが全部終わっていれば自由に変えられる。
def quota_done_now(db: Session) -> bool:
    """今日のノルマ（必須＋今日の習慣）が全部終わっているか（quota_status をその場で計算する。DB に書かない）"""
    return quota_status(db)["done"]


def deny_if_locked(db: Session, what: str) -> None:
    if not quota_done_now(db):
        raise HTTPException(status_code=423,
                            detail=f"制限中は{what}できません（解放条件が減るため）。"
                                   "今日のノルマが全部終わってから変更してください")


def replace_must_titles(db: Session, titles: list[str]) -> None:
    """今日の必須をタイトルだけで丸ごと差し替え（貼り付け欄用。タグ・締切なし）。commit は呼び出し側"""
    replace_must_rows(db, [{"title": x} for x in titles])


def sync_periodic(db: Session, tasks: list[dict]) -> None:
    """週単位・不定期の一覧を todo_items に同期（タイトルで突き合わせ。無いものは削除）。commit は呼び出し側"""
    wanted = {str(p.get("title", "")).strip(): max(0, int(p.get("every_days") or 0))
              for p in tasks if str(p.get("title", "")).strip()}
    created = clock.now_str()
    existing = {
        it.title: it for it in db.execute(
            select(models.TodoItem).where(models.TodoItem.kind == models.KIND_PERIODIC)
        ).scalars().all()
    }
    for title, it in existing.items():
        if title not in wanted:
            db.delete(it)   # 完了記録は外部キーの ON DELETE CASCADE で DB が一緒に消す
    for i, (title, every) in enumerate(wanted.items()):
        it = existing.get(title)
        if it is None:
            db.add(models.TodoItem(kind=models.KIND_PERIODIC, title=title, every_days=every,
                                   enabled=True, created=created, sort=i))
        else:
            it.every_days = every
            it.enabled = True
            it.sort = i


def completions_since(db: Session, since: str) -> dict[str, dict[int, str]]:
    """{date: {item_id: level}} を since 以降で"""
    out: dict[str, dict[int, str]] = {}
    for c in db.execute(
        select(models.TodoCompletion).where(models.TodoCompletion.date >= since)
    ).scalars().all():
        out.setdefault(c.date, {})[c.item_id] = c.level or "full"
    return out


def upsert_habit(db: Session, title: str, weekdays: set, start: str, end: str) -> None:
    """習慣の登録（POST /api/habits）：同名の習慣がなければ作り、あれば曜日を足して有効にする。
    既にある習慣の開始・終了時刻は変えない。commit は呼び出し側"""
    item = db.execute(
        select(models.TodoItem).where(models.TodoItem.kind == models.KIND_HABIT, models.TodoItem.title == title)
    ).scalars().first()
    if item is None:
        db.add(models.TodoItem(kind=models.KIND_HABIT, title=title, weekdays=join_weekdays(weekdays),
                               start=start, end=end, enabled=True, created=clock.now_str()))
    else:
        item.weekdays = join_weekdays(weekday_set(item) | {int(w) for w in weekdays})
        item.enabled = True


def replace_must_rows(db: Session, rows: list[dict], initial: bool = False) -> None:
    """今日の必須を丸ごと差し替え（タグ・締切・紐づけ付き）。commit は呼び出し側。
    同名の当日完了記録は引き継ぐ。行にタグ・締切・紐づけが無ければ同名の旧項目から引き継ぐ
    （貼り付け欄からの差し替えで起動画面の設定が消えないように）。
    制限中に、まだ終わっていない今日の必須を消すことはできない（423）。確認しないのは
    その日の最初の「今日を始める」（initial=True。confirm_day_setup だけが渡す）のときだけ"""
    now = clock.now()
    t = clock.today_str(now)
    created = clock.now_str(now)
    old_items = must_items_for_date(db, t)
    comp = completions_on(db, t)
    if not initial:
        new_titles = {r["title"] for r in rows}
        removed = [it.title for it in old_items if it.title not in new_titles and it.id not in comp]
        if removed:
            deny_if_locked(db, f"まだ終わっていない必須（{'、'.join(removed)[:60]}）を消すこと")
    old_comp = {}
    old_meta = {}
    for it in old_items:
        old_meta[it.title] = (it.tag or "", it.due_date or "", it.asg_id)
        c = comp.get(it.id)
        if c is not None:
            old_comp[it.title] = (c.at, c.level)
            db.delete(c)
        db.delete(it)
    db.flush()
    for i, r in enumerate(rows):
        m_tag, m_due, m_asg = old_meta.get(r["title"], ("", "", None))
        item = models.TodoItem(kind=models.KIND_MUST, title=r["title"], date=t, enabled=True, created=created,
                               sort=i, tag=r.get("tag") or m_tag, due_date=r.get("due_date") or m_due,
                               asg_id=r.get("asg_id") or m_asg)
        db.add(item)
        db.flush()
        if r["title"] in old_comp:
            at, level = old_comp[r["title"]]
            mark_done(db, item.id, t, level, at=at)


def check_habit_times(start: str, end: str) -> None:
    """習慣の時間帯：両方空（時間帯なし）か、両方ある・開始と終了が違う（422）"""
    if bool(start) != bool(end):
        raise HTTPException(status_code=422, detail="習慣の時間帯は開始と終了の両方を入れてください（時間帯なしは両方空）")
    if start and start == end:
        raise HTTPException(status_code=422, detail="習慣の開始と終了が同じ時刻です")


def counts_for_gate(db: Session, item) -> bool:
    """解放条件に入っている項目か（有効な習慣、または今日のまだ終わっていない必須）"""
    if item.kind == models.KIND_HABIT:
        return bool(item.enabled)
    if item.kind == models.KIND_MUST:
        t = clock.today_str()
        return item.date == t and bool(item.enabled) and completion(db, item.id, t) is None
    return False


def delete_item_by_id(db: Session, item: models.TodoItem) -> None:
    """やることを1件消す（制限中は解放条件に入っているものは 423。commit は呼び出し側）"""
    if counts_for_gate(db, item):
        deny_if_locked(db, "解放条件に入っている項目を削除すること")
    db.delete(item)   # 完了記録は外部キーの ON DELETE CASCADE で DB が一緒に消す
