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


def get_pool(settings: dict, mock_exam_done: bool, must: list | None = None,
             items: list | None = None) -> list:
    """勉強の抽選プール。

    0) 今日の必須（todo_items kind=must）に未完了があればそこからのみ（従来どおり）
    1) 無ければ、ルーレット項目（assignments：未完了・有効）のうち「締め切り」の段階（roulette_stage＝1。
       期限切れ〜7日後）だけから抽選する（2026-11-08 依頼者の決定）
    2) 締め切りの項目が無ければ「長期」の段階（期限が8日以上先・期限なし）＋（未実施なら）TOEIC模擬試験
    段階の中の重みは従来どおり item_weight（重点×3・期限が近いほど×2〜3）。
    must / items は呼び出し側（focus_api）が DB から渡す。
    items は [(title, focus), ...] か [(title, focus, days_left), ...]（days_left＝期限まであと何日。None＝期限なし）。
    """
    must = list(must or [])
    if must:
        return must
    rows = []
    for it in (items or []):
        title, focus = it[0], it[1]
        days_left = it[2] if len(it) > 2 else None
        rows.append((title, bool(focus), days_left))
    stage1 = [r for r in rows if roulette_stage(r[2]) == 1]
    pool = []
    for title, focus, days_left in (stage1 or rows):
        pool.extend([title] * item_weight(focus, days_left))
    if stage1:
        return pool
    # 今の動き：mock_exam_done（daily_state）は日付が変わっても戻らない（crud._DATE_RESET_VALUES に無い）ので、
    # 一度「模試」を選ぶと、それ以降「TOEIC模擬試験」は抽選に出てこない。
    # 依頼者への質問：模試は「一度だけ」でよいか、日付が変わったら（または週ごとに）また出すか。決まるまで動きは変えない
    if not mock_exam_done:
        pool.append("TOEIC模擬試験(2時間)")
    return pool or ["（勉強項目がありません・編集モードで追加/有効化してください）"]


def roll_once(settings: dict, last_was_refresh: bool, force_study_only: bool,
              mock_exam_done: bool, can_game: bool, must: list | None = None,
              items: list | None = None) -> dict:
    """ルーレット1回分の抽選。

    気分転換の次・SOS明け・短縮修了後は『勉強のみ』
    （気分転換は「なし(連続お休み)」になる）。
    must（今日の必須の未完了一覧）があれば勉強側はそこからのみ抽選する（気分転換側は通常どおり）。
    """
    study_only = last_was_refresh or force_study_only
    refresh_pool = active_items(settings, "refresh_list") + (GAME_LIST if can_game else [])
    refresh_pool = refresh_pool or ["（気分転換項目がありません）"]
    return {
        "勉強": random.choice(get_pool(settings, mock_exam_done, must, items)),
        "気分転換": "なし(連続お休み)" if study_only else random.choice(refresh_pool),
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
