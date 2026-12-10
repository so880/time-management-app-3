"""抽選・所要時間・ゲーム解放の基本条件。

- 抽選（roll_once / get_pool / active_items）
- 所要時間の決定（模試120分／勉強はランダム／気分転換15〜30分）
- ゲーム解放の基本条件（今日のデータ・勉強≥目標・ゲームができる時間帯＝policy.GAME_WINDOW）
"""
import random
from datetime import datetime

from . import clock, policy
from .config import DEFAULT_STUDY_TARGET_MIN, GAME_LIST, ROULETTE_DEADLINE_DAYS


def active_items(settings: dict, key_name: str) -> list:
    """設定のリスト（気分転換の項目 refresh_list など）。空・壊れていれば []"""
    items = settings.get(key_name) or []
    return [t for t in items if str(t).strip()] if isinstance(items, list) else []


FOCUS_WEIGHT = 3   # 重点（🔥）は3倍


def deadline_weight(days_left: int | None) -> int:
    """期限が近いほど出やすくする倍率（2026-11-08 依頼者の承認）。
    期限なし ×1／期限切れ・今日・明日（あと1日以下）×3／あと2〜6日 ×2／あと7日以上 ×1"""
    if days_left is None:
        return 1
    if days_left <= 1:
        return 3
    if days_left <= 6:
        return 2
    return 1


def item_weight(focus: bool, days_left: int | None = None) -> int:
    """ルーレット項目1件の重み＝（重点なら3、違えば1）×期限の倍率。最大9"""
    return (FOCUS_WEIGHT if focus else 1) * deadline_weight(days_left)


def roulette_stage(days_left: int | None, deadline_days: int = ROULETTE_DEADLINE_DAYS) -> int:
    """ルーレット項目の段階。1＝締め切り（期限切れ〜今日から deadline_days 日後まで。その日を含む）／
    2＝長期（期限がそれより先・期限なし）"""
    return 1 if days_left is not None and days_left <= deadline_days else 2


MOCK_EXAM_TITLE = "TOEIC模擬試験(2時間)"
EMPTY_POOL_TITLE = "（勉強項目がありません・編集モードで追加/有効化してください）"

# ルーレット（ホームの「次の1つ」）の段（2026-12-07 依頼者の決定 3・4）。前の段に1つでもあれば、その段からだけ出す
STAGE_MUST = 1        # ① 今日の必須の未完了
STAGE_TODAY = 2       # ② シートの1段目（締め切りが近いもの・今日やる分）
STAGE_WEEK = 3        # ③ シートの2段目と、ルーレット項目で期限が7日以内（期限切れを含む）
STAGE_LATER = 4       # ④ シートの3段目で締め切りのあるものと、ルーレット項目で期限が8日以上先
STAGE_NO_DUE = 5      # ⑤ 締め切りのないもの（シート・ルーレット項目・TOEIC模擬試験）。ほかが全部ないときだけ
STAGE_LABEL = {STAGE_MUST: "今日の必須", STAGE_TODAY: "締め切りが近いもの", STAGE_WEEK: "今週（7日以内）",
               STAGE_LATER: "先のもの", STAGE_NO_DUE: "締め切りなし"}
SHEET_URGENT_REASONS = ("締切が今日", "期限切れ")   # シートの1段目の理由のうち「終わった／終わっていない」の2択のもの


def sheet_today_weight(reasons: list | None, today_min) -> int:
    """シートの1段目の重み：期限切れ・締め切りが今日 ×3／1日の上限を超えた（今日の分がある）×2／やる日が今日など ×1"""
    if any(r in SHEET_URGENT_REASONS for r in (reasons or [])):
        return 3
    if isinstance(today_min, (int, float)) and not isinstance(today_min, bool) and today_min > 0:
        return 2
    return 1


def _name_key(title) -> str:
    return str(title or "").strip().casefold()


def roulette_candidates(mock_exam_done: bool, must: list | None = None, items: list | None = None,
                        sheet: dict | None = None, live=()) -> tuple[int, list[dict], dict[int, int]]:
    """勉強の抽選の候補（2026-12-07 依頼者の決定。前の段に候補があれば、その段からだけ出す）。

    ① 今日の必須（todo_items kind=must）の未完了
    ② シートの1段目（今日やる分）。重み：sheet_today_weight
    ③ シートの2段目＋ルーレット項目（assignments）で期限が7日以内（期限切れを含む）。重み：期限の倍率（重点×3）
    ④ シートの3段目で締め切りのあるもの＋ルーレット項目で期限が8日以上先。重み：×1（重点×3）
    ⑤ 締め切りのないもの（シート・ルーレット項目）＋（未実施なら）TOEIC模擬試験。ほかが全部ないときだけ
    同じ名前の決まり：
      - シートの行どうしは ID で区別して両方残す（同じ名前の行が2つあっても消さない）
      - シートでない候補（必須・ルーレット項目・模試）どうしは、いちばん先の段の1つだけ（重みは大きいほう）
      - シートの行と同じ名前のシートでない候補は、シートの行にまとめる（sheet_task_id を外さない）。
        段は先のほう・重みは大きいほう。同じ名前のシートの行が2つ以上あれば、いちばん先の段の行にまとめる
    live：いま計測している項目の名前（小窓・集中モード）。どの種類の候補にも出さない
    must / items / sheet は呼び出し側（focus_api）が渡す（シートの出さない行はもう除いてある）：
      items：[(title, focus), ...] か [(title, focus, days_left), ...]（days_left＝期限まであと何日。None＝期限なし）
      sheet：{"today": [{id, name, reasons, today_min}], "week": [{id, name, days_left}], "rest": [{id, name, days_left}]}
    戻り値：(出す段, 候補 [{title, weight, stage, sheet_task_id, kind, days_left}], 段ごとの件数 {段: 件数})
    """
    skip = {_name_key(n) for n in live or () if _name_key(n)}
    sheet_rows: list[dict] = []
    others: dict[str, dict] = {}

    def row(stage: int, title, weight: int, kind: str, sheet_id: str = "", days_left=None, **extra) -> dict | None:
        title = str(title or "").strip()
        if not title or _name_key(title) in skip:
            return None
        return {"title": title, "weight": max(1, int(weight)), "stage": stage, "sheet_task_id": sheet_id,
                "kind": kind, "days_left": days_left, **extra}

    def add_other(r: dict | None) -> None:
        if r is None:
            return
        key = _name_key(r["title"])
        cur = others.get(key)
        if cur is None or r["stage"] < cur["stage"]:
            if cur is not None:
                r["weight"] = max(r["weight"], cur["weight"])
            others[key] = r
        else:
            cur["weight"] = max(cur["weight"], r["weight"])

    for t in must or []:
        add_other(row(STAGE_MUST, t, 1, "must"))
    sheet = sheet or {}
    for r in sheet.get("today") or []:
        sheet_rows.append(row(STAGE_TODAY, r.get("name"), sheet_today_weight(r.get("reasons"), r.get("today_min")),
                              "sheet", str(r.get("id") or ""), r.get("days_left"), reasons=list(r.get("reasons") or []),
                              today_min=r.get("today_min"), per_day=r.get("per_day")))
    for r in sheet.get("week") or []:
        sheet_rows.append(row(STAGE_WEEK, r.get("name"), deadline_weight(r.get("days_left")), "sheet",
                              str(r.get("id") or ""), r.get("days_left"), per_day=r.get("per_day")))
    for r in sheet.get("rest") or []:
        dl = r.get("days_left")
        sheet_rows.append(row(STAGE_LATER if dl is not None else STAGE_NO_DUE, r.get("name"), 1, "sheet",
                              str(r.get("id") or ""), dl, per_day=r.get("per_day")))
    sheet_rows = [r for r in sheet_rows if r is not None]
    for it in items or []:
        title, focus = it[0], bool(it[1])
        dl = it[2] if len(it) > 2 else None
        stage = STAGE_NO_DUE if dl is None else STAGE_WEEK if roulette_stage(dl) == 1 else STAGE_LATER
        add_other(row(stage, title, item_weight(focus, dl), "assignment", "", dl, focus=focus))
    # 今の動き：mock_exam_done（daily_state）は日付が変わっても戻らない（crud._DATE_RESET_VALUES に無い）ので、
    # 一度「模試」を選ぶと、それ以降「TOEIC模擬試験」は抽選に出てこない。
    # 依頼者への質問：模試は「一度だけ」でよいか、日付が変わったら（または週ごとに）また出すか。決まるまで動きは変えない
    if not mock_exam_done:
        add_other(row(STAGE_NO_DUE, MOCK_EXAM_TITLE, 1, "mock"))
    # シートでない候補と同じ名前のシートの行があれば、いちばん先の段のシートの行にまとめる
    first_sheet: dict[str, dict] = {}
    for r in sorted(sheet_rows, key=lambda r: r["stage"]):
        first_sheet.setdefault(_name_key(r["title"]), r)
    merged = list(sheet_rows)
    for key, o in others.items():
        target = first_sheet.get(key)
        if target is None:
            merged.append(o)
            continue
        target["stage"] = min(target["stage"], o["stage"])
        target["weight"] = max(target["weight"], o["weight"])
    counts = {s: 0 for s in STAGE_LABEL}
    for r in merged:
        counts[r["stage"]] += 1
    for s in sorted(counts):
        if counts[s]:
            return s, [r for r in merged if r["stage"] == s], counts
    return 0, [], counts


def get_pool(mock_exam_done: bool, must: list | None = None, items: list | None = None,
             sheet: dict | None = None, live=()) -> list:
    """勉強の抽選プール（名前を重みの数だけ並べたもの）。決まりは roulette_candidates。空なら案内の1件"""
    _stage, cands, _counts = roulette_candidates(mock_exam_done, must, items, sheet, live)
    pool = [c["title"] for c in cands for _ in range(c["weight"])]
    return pool or [EMPTY_POOL_TITLE]


def pick_candidate(cands: list[dict]) -> dict:
    """重みつきで1つ選ぶ。空なら案内の1件（始められる名前ではない）"""
    if not cands:
        return {"title": EMPTY_POOL_TITLE, "weight": 1, "stage": 0, "sheet_task_id": "", "kind": "empty", "days_left": None}
    return random.choices(cands, weights=[c["weight"] for c in cands], k=1)[0]


def roll_once(settings: dict, last_was_refresh: bool, force_study_only: bool,
              mock_exam_done: bool, can_game: bool, must: list | None = None,
              items: list | None = None, sheet: dict | None = None, live=()) -> dict:
    """ルーレット1回分の抽選。

    気分転換の次・SOS明け・短縮修了後は『勉強のみ』
    （気分転換は「なし(連続お休み)」になる）。
    勉強側の決まりは roulette_candidates（今日の必須 → シートの1段目 → 7日以内 → 先のもの → 締め切りなし）。
    シートの行が出たら sheet_task_id にその ID（集中モードで始めると記録をそのやることに結び付ける）。
    """
    study_only = last_was_refresh or force_study_only
    refresh_pool = active_items(settings, "refresh_list") + (GAME_LIST if can_game else [])
    refresh_pool = refresh_pool or ["（気分転換項目がありません）"]
    _stage, cands, _counts = roulette_candidates(mock_exam_done, must, items, sheet, live)
    picked = pick_candidate(cands)
    return {
        "勉強": picked["title"],
        "気分転換": "なし(連続お休み)" if study_only else random.choice(refresh_pool),
        "sheet_task_id": picked["sheet_task_id"],
    }


def pick_duration(settings: dict, category: str, task_name: str) -> tuple[int, bool]:
    """タスクの所要時間（分）を決める。

    戻り値: (duration, is_mock_exam)
    """
    if "模試" in task_name or "模擬" in task_name:
        return 120, True
    if category == "勉強":
        dmin = int(settings.get("study_dur_min", 30))
        dmax = int(settings.get("study_dur_max", 60))
        if dmin > dmax:
            dmin, dmax = dmax, dmin
        return random.randint(dmin, dmax), False
    return random.randint(15, 30), False


def is_unlock_time(now: datetime | None = None) -> bool:
    """ゲームができる時間帯か（policy.GAME_WINDOW＝07:00〜21:00 固定。引数で変えられない）"""
    now = now or clock.now()
    return policy.in_window(now.strftime("%H:%M"), policy.GAME_WINDOW["start"], policy.GAME_WINDOW["end"])


def study_goal_met(target_date: str, study_time_total: int, target_value: int,
                   now: datetime | None = None) -> bool:
    """ゲームの基本条件のうち、時間帯を除いた部分（今日のデータ・勉強時間 ≥ 目標）。
    ゲームの基本条件＝これ かつ is_unlock_time。「いまゲームができるか」は必ず services.gate.gate_state の
    game_unlocked を使う（ノルマ完了・承認された解除・特例もそこで合わせて見る）"""
    now = now or clock.now()
    if target_date != now.date().isoformat():
        return False
    return int(study_time_total or 0) >= int(target_value or DEFAULT_STUDY_TARGET_MIN)
