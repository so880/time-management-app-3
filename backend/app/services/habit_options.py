"""習慣ごとの設定（画角外・最低時間・記録だけ・カメラ停止）と在席判定の設定（settings）を読む・書く。

presence_api（在席判定の API）・quota（ノルマの判定）・life_habits（習慣の画面）が使う。
弱める変更（完了しやすくなる方向）は翌日から有効（since / prev）。設定の形は presence_api の説明を参照。
制限中（今日のノルマ未完了）は弱める変更そのものを presence_api が 423 で断る（2026-11-10 依頼者の決定）。

習慣の完了の数え方（2026-11-10）：ふつうの習慣は「タイマーの分のうちカメラで席にいた分」（services/presence）。
画角外・カメラ停止・記録だけの習慣（timer_only）は、これまでどおりタイマーの分だけで数える。
カメラ停止（camera_off）は「カメラを開かない」ことはすぐ効く（面接の練習アプリがカメラを使うため）が、
「タイマーだけで数える」ことは他の弱める変更と同じく翌日から（count_camera_off）。
"""
import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .. import clock, crud
from . import presence

logger = logging.getLogger(__name__)

OFF_CAMERA_MIN_FLOOR = 10 # 画角外習慣の最低時間（分）はこれ未満にできない
CAMERA_INDEX_MAX = 9   # camera_index に入れられる上限（ワーカーの「確認」は 0〜4 を探す）


def _settings(db: Session) -> dict:
    return crud.get_all_settings(db)


def presence_config(db: Session) -> dict:
    """在席判定の設定（今日の有効値と、翌日から有効になる予定の値）"""
    s = _settings(db)
    today = clock.today_str()
    return {
        **presence.enabled_info(s, today),
        **presence.mode_info(s, today),
        "thresholds": presence.thresholds(s, today),
        "camera_index": _camera_index(s),
    }


def _camera_index(s: dict) -> int:
    try:
        return max(0, min(CAMERA_INDEX_MAX, int(s.get("camera_index") or 0)))
    except (TypeError, ValueError):
        return 0


def habit_option(db_or_settings, item, day: str | None = None) -> dict:
    """習慣ごとの設定（画角外・最低時間）。item は習慣の行（todo_items）。弱める変更は since（翌日）まで prev が有効"""
    s = db_or_settings if isinstance(db_or_settings, dict) else _settings(db_or_settings)
    day = day or clock.today_str()
    opts = s.get("habit_options") or {}
    o = opts.get(str(item.id)) if isinstance(opts, dict) else None
    if not isinstance(o, dict):
        return _with_timer_only({"off_camera": False, "min_minutes": 0, "record_only": False, "camera_off": False,
                                 "count_camera_off": False})
    camera_off = bool(o.get("camera_off", False))   # カメラを開かないこと（すぐ効く）
    cur = {"off_camera": bool(o.get("off_camera", False)), "min_minutes": int(o.get("min_minutes") or 0),
           "record_only": bool(o.get("record_only", False)), "camera_off": camera_off,
           "count_camera_off": camera_off}
    if o.get("since") and day < str(o.get("since")) and isinstance(o.get("prev"), dict):
        p = o["prev"]
        return _with_timer_only({
            "off_camera": bool(p.get("off_camera", False)), "min_minutes": int(p.get("min_minutes") or 0),
            "record_only": bool(p.get("record_only", False)), "camera_off": camera_off,
            # 「タイマーだけで数える」のは前の値（この項目の無い古い設定は「カメラ停止でない」＝厳しい側）
            "count_camera_off": bool(p.get("camera_off", False)),
            "pending": _with_timer_only(dict(cur)), "since": o.get("since")})
    return _with_timer_only(cur)


def _with_timer_only(opt: dict) -> dict:
    """timer_only：タイマーの分だけで完了を数える習慣か（画角外・カメラ停止・記録だけ）。
    それ以外は在席の確かめ（タイマーの分のうち席にいた分）で数える"""
    opt["timer_only"] = bool(opt.get("off_camera") or opt.get("record_only") or opt.get("count_camera_off"))
    return opt


def _flag(db_or_settings, item, day: str | None, key: str, fallback: str) -> bool:
    """habit_option の key が真か。設定が読めないときは False（制限が弱まらない側）にして記録に残す"""
    try:
        return bool(habit_option(db_or_settings, item, day).get(key))
    except (TypeError, ValueError, AttributeError):
        logger.exception("習慣の設定（habit_options）を読めません。%s扱いにします", fallback)
        return False


def timer_only(db_or_settings, item, day: str | None = None) -> bool:
    """その習慣をタイマーの分だけで数えるか（読めないときは False＝在席で数える側）"""
    return _flag(db_or_settings, item, day, "timer_only", "在席で数える")


def is_record_only(db_or_settings, item, day: str | None = None) -> bool:
    """「記録だけ」の習慣か（解放条件・全画面ロックの対象外。F23）。item は習慣の行。
    設定が読めないときは False（＝解放条件に入れる。制限が弱まらない側）"""
    return _flag(db_or_settings, item, day, "record_only", "記録だけではない")


def weaker_change(new: dict, old: dict) -> bool:
    """習慣設定が「完了しやすくなる方向」か（画角外にする／最低時間を短くする／記録だけにする／
    カメラ停止にする＝タイマーだけで数える）。old は今日の有効値（habit_option の形）"""
    if new.get("record_only") and not old.get("record_only"):
        return True
    if new.get("camera_off") and not old.get("count_camera_off"):
        return True
    if new["off_camera"] and not old["off_camera"]:
        return True
    if new["off_camera"] and old["off_camera"] and 0 < new["min_minutes"] < (old["min_minutes"] or 10 ** 6):
        return True
    return False


def normalized_option(off_camera: bool, min_minutes: int, window_minutes: int,
                      record_only: bool = False, camera_off: bool = False) -> dict:
    """画面から届いた値をそろえる（画角外の最低時間の下限・上限）。不正なら 422"""
    min_minutes = int(min_minutes or 0)
    if off_camera:
        if min_minutes <= 0:
            min_minutes = window_minutes
        if min_minutes < OFF_CAMERA_MIN_FLOOR:
            raise HTTPException(status_code=422, detail=f"最低時間は {OFF_CAMERA_MIN_FLOOR} 分以上にしてください")
        if window_minutes and min_minutes > window_minutes:
            min_minutes = window_minutes
    else:
        min_minutes = 0
    return {"off_camera": bool(off_camera), "min_minutes": min_minutes, "record_only": bool(record_only),
            "camera_off": bool(camera_off)}


def is_weaker_option(db: Session, item, off_camera: bool, min_minutes: int, window_minutes: int,
                     record_only: bool = False, camera_off: bool = False) -> bool:
    """この変更が弱める変更か（presence_api が制限中に断るかどうかの判断に使う）"""
    new = normalized_option(off_camera, min_minutes, window_minutes, record_only, camera_off)
    return weaker_change(new, habit_option(_settings(db), item, clock.today_str()))


def set_habit_option(db: Session, item, off_camera: bool, min_minutes: int, window_minutes: int,
                     record_only: bool = False, camera_off: bool = False) -> dict:
    """画角外・最低時間・記録だけ・カメラ停止 を保存（item は習慣の行）。
    弱める変更は翌日から（since=明日、prev=今の有効値）。カメラ停止の「カメラを開かない」はすぐ効く。
    commit は呼び出し側"""
    new = normalized_option(off_camera, min_minutes, window_minutes, record_only, camera_off)
    s = _settings(db)
    today = clock.today_str()
    eff = habit_option(s, item, today)
    if weaker_change(new, eff):
        new.update({"since": clock.shift_day(today, 1),
                    "prev": {"off_camera": eff["off_camera"], "min_minutes": eff["min_minutes"],
                             "record_only": bool(eff.get("record_only")),
                             "camera_off": bool(eff.get("count_camera_off"))}})
    opts = dict(s.get("habit_options") or {})
    opts[str(item.id)] = new
    crud.set_setting(db, "habit_options", opts)
    return habit_option({"habit_options": opts}, item, today)
