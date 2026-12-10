"""「弱める変更は翌日から有効」（since / prev）の読み方を固定するテスト。

- 在席判定・勉強ではない状態の設定：{"value", "since", "prev"} か、そのままの値（古い形）
- 習慣ごとの設定（habit_options）：{off_camera, min_minutes, record_only, camera_off, since, prev: {...}}
境目の日（since の前日・当日・翌日）、since / prev の有無、古い形の値、読めない値を確かめる。
"""
import logging
from types import SimpleNamespace

import pytest

from app.services import activity, habit_options, presence

SINCE = "2026-11-12"
BEFORE, ON, AFTER = "2026-11-11", "2026-11-12", "2026-11-13"


@pytest.mark.parametrize("raw,default,day,expected", [
    (None, False, ON, (False, None, "")),                       # 設定なし → 既定
    (True, False, ON, (True, None, "")),                        # 古い形（そのままの値）
    (False, True, ON, (False, None, "")),
    (0, 5, ON, (0, None, "")),                                  # 偽の値でも None でなければそのまま
    ("", "eval", ON, ("", None, "")),
    ("record", "eval", ON, ("record", None, "")),
    ({"score": 0.5}, {}, ON, ({"score": 0.5}, None, "")),       # value の無い dict はそのまま
    ({"value": "on"}, "eval", ON, ("on", None, "")),            # since なし
    ({"value": "on", "since": ""}, "eval", ON, ("on", None, "")),
    ({"value": "on", "since": None, "prev": "eval"}, "eval", ON, ("on", None, "")),
    ({"value": None}, "eval", ON, (None, None, "")),            # value が None でも既定にしない
    ({"value": False, "since": SINCE, "prev": True}, False, BEFORE, (True, False, SINCE)),   # 前日：前の値
    ({"value": False, "since": SINCE, "prev": True}, False, ON, (False, None, "")),          # 当日：新しい値
    ({"value": False, "since": SINCE, "prev": True}, False, AFTER, (False, None, "")),       # 翌日以後も新しい値
    ({"value": "record", "since": SINCE}, "eval", BEFORE, ("eval", "record", SINCE)),        # prev なし → 既定
    ({"value": "record", "since": SINCE, "prev": None}, "eval", BEFORE, (None, "record", SINCE)),
    ({"since": SINCE, "prev": True}, False, BEFORE, ({"since": SINCE, "prev": True}, None, "")),  # value なし
])
def test_effective_value(raw, default, day, expected):
    # 在席判定・勉強ではない状態の設定の読み方（どちらも presence.effective_value を使う）
    assert presence.effective_value(raw, default, day) == expected


def test_presence_and_activity_settings_follow_since():
    s = {presence.KEY_ENABLED: {"value": False, "since": SINCE, "prev": True},
         activity.KEY_STAGE: {"value": "record", "since": SINCE, "prev": "on"}}
    assert presence.enabled_on(s, BEFORE) is True and presence.enabled_on(s, ON) is False
    assert presence.enabled_info(s, BEFORE) == {"enabled": True, "enabled_pending": False, "enabled_since": SINCE}
    assert presence.enabled_info(s, ON) == {"enabled": False, "enabled_pending": None, "enabled_since": ""}
    assert activity.stage_info(s, BEFORE)["stage"] == "on" and activity.stage_info(s, BEFORE)["pending"] == "record"
    assert activity.stage_info(s, ON)["stage"] == "record" and activity.stage_info(s, ON)["pending"] is None
    th = {presence.KEY_THRESHOLDS: {"score": {"value": 0.5, "since": SINCE, "prev": 0.8}}}
    assert presence.thresholds(th, BEFORE)["score"] == 0.8 and presence.thresholds(th, BEFORE)["score_pending"] == 0.5
    assert presence.thresholds(th, ON)["score"] == 0.5


# ---------- 習慣ごとの設定 ----------
ITEM = SimpleNamespace(id=7)
STRICT = {"off_camera": False, "min_minutes": 0, "record_only": False, "camera_off": False}


def _opt(o):
    return {"habit_options": {"7": o}}


def test_habit_option_without_setting_is_strict():
    for s in ({}, {"habit_options": None}, {"habit_options": []}, _opt("x")):
        assert habit_options.habit_option(s, ITEM, ON) == {**STRICT, "count_camera_off": False, "timer_only": False}


def test_habit_option_since_boundaries():
    o = {"off_camera": True, "min_minutes": 20, "record_only": False, "camera_off": False,
         "since": SINCE, "prev": dict(STRICT)}
    before = habit_options.habit_option(_opt(o), ITEM, BEFORE)
    assert before["off_camera"] is False and before["timer_only"] is False and before["since"] == SINCE
    assert before["pending"]["off_camera"] is True and before["pending"]["timer_only"] is True
    for day in (ON, AFTER):
        cur = habit_options.habit_option(_opt(o), ITEM, day)
        assert cur["off_camera"] is True and cur["min_minutes"] == 20 and cur["timer_only"] is True
        assert "pending" not in cur and "since" not in cur


def test_habit_option_without_prev_dict_uses_current():
    # prev が dict でない（壊れた・古い形）なら今の値（since だけでは前の値を作れない）
    for prev in (None, True, "x"):
        o = {"record_only": True, "since": SINCE, "prev": prev}
        cur = habit_options.habit_option(_opt(o), ITEM, BEFORE)
        assert cur["record_only"] is True and "pending" not in cur
    cur = habit_options.habit_option(_opt({"record_only": True}), ITEM, BEFORE)   # since なし
    assert cur["record_only"] is True and cur["timer_only"] is True


def test_habit_option_camera_off_now_but_counting_from_next_day():
    # カメラを開かないことはすぐ、タイマーだけで数えるのは翌日から。prev に camera_off の無い古い形は「カメラ停止でない」
    o = {"camera_off": True, "since": SINCE, "prev": {"off_camera": False, "min_minutes": 0, "record_only": False}}
    before = habit_options.habit_option(_opt(o), ITEM, BEFORE)
    assert before["camera_off"] is True and before["count_camera_off"] is False and before["timer_only"] is False
    assert before["pending"]["count_camera_off"] is True and before["pending"]["timer_only"] is True
    on = habit_options.habit_option(_opt(o), ITEM, ON)
    assert on["camera_off"] is True and on["count_camera_off"] is True and on["timer_only"] is True


@pytest.mark.parametrize("o,timer_only,record_only", [
    (dict(STRICT), False, False),
    ({**STRICT, "off_camera": True, "min_minutes": 15}, True, False),
    ({**STRICT, "record_only": True}, True, True),
    ({**STRICT, "camera_off": True}, True, False),
    ({**STRICT, "record_only": True, "since": SINCE, "prev": dict(STRICT)}, False, False),   # 前日は前の値
])
def test_timer_only_and_record_only(o, timer_only, record_only):
    assert habit_options.timer_only(_opt(o), ITEM, BEFORE) is timer_only
    assert habit_options.is_record_only(_opt(o), ITEM, BEFORE) is record_only


def test_unreadable_habit_option_is_strict_and_logged(caplog):
    broken = _opt({"min_minutes": "abc", "record_only": True, "off_camera": True})
    with caplog.at_level(logging.ERROR, logger=habit_options.logger.name):
        assert habit_options.timer_only(broken, ITEM, ON) is False
        assert habit_options.is_record_only(broken, ITEM, ON) is False
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs == ["習慣の設定（habit_options）を読めません。在席で数える扱いにします",
                    "習慣の設定（habit_options）を読めません。記録だけではない扱いにします"]
