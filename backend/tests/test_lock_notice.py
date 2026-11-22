"""制限が始まる前のお知らせ（lock_notice.py）の判断のテスト。表示だけで、制限の判定は変えないことも確かめる"""
from datetime import date, datetime

import pytest

from app import crud, models, policy
from app.services import gate

DAY = "2026-11-06"


def at(hm, sec=0):
    h, m = map(int, hm.split(":"))
    return datetime(2026, 11, 6, h, m, sec)


# ---------- 次に制限へ戻る時刻（policy.next_lock_at） ----------
def test_game_locks_at_21():
    kw = dict(goal_met=True, tasks_done=True)
    assert policy.next_lock_at("game", at("20:50"), **kw) == "21:00"
    assert policy.next_lock_at("game", at("20:59", 30), **kw) == "21:00"
    assert policy.next_lock_at("game", at("21:00"), **kw) is None          # もう制限中
    assert policy.next_lock_at("game", at("06:59"), **kw) is None          # 時間帯の前（制限中）


def test_game_not_unlocked_has_no_lock_time():
    assert policy.next_lock_at("game", at("20:50"), goal_met=False, tasks_done=True) is None
    assert policy.next_lock_at("game", at("20:50"), goal_met=True, tasks_done=False) is None


def test_site_has_no_21_end_but_relocks_at_midnight():
    assert policy.next_lock_at("site", at("20:50"), goal_met=False, tasks_done=True) == "24:00"


def test_unlock_window_end():
    eu = {"date": DAY, "gates": "game+site", "start": "13:00", "end": "15:00"}
    # ノルマ未完了で、承認された解除の時間帯だけ解放 → 終わりの時刻で制限に戻る
    assert policy.next_lock_at("site", at("14:50"), goal_met=False, tasks_done=False, eu=eu) == "15:00"
    assert policy.next_lock_at("game", at("14:50"), goal_met=False, tasks_done=False, eu=eu) == "15:00"
    # ノルマが終わっていれば、解除の終わりでは戻らない（ゲームは 21:00、サイトは戻らない）
    assert policy.next_lock_at("site", at("14:50"), goal_met=True, tasks_done=True, eu=eu) == "24:00"
    assert policy.next_lock_at("game", at("14:50"), goal_met=True, tasks_done=True, eu=eu) == "21:00"
    # 対象外・別の日の解除は数えない
    eu_site = dict(eu, gates="site")
    assert policy.next_lock_at("game", at("14:50"), goal_met=False, tasks_done=False, eu=eu_site) is None
    assert policy.next_lock_at("site", at("14:50"), goal_met=False, tasks_done=False,
                               eu=dict(eu, date="2026-11-05")) is None


def test_exemption_end_and_overlap():
    ex = [{"start": "19:30", "end": "21:30"}]
    # 特例が 21:00 をまたぐ → 21:00 では戻らず、特例の終わり 21:30 で戻る
    assert policy.next_lock_at("game", at("20:50"), goal_met=True, tasks_done=True, exemptions=ex) == "21:30"
    # ノルマ未完了で特例だけで解放 → 特例の終わり
    assert policy.next_lock_at("site", at("21:20"), goal_met=False, tasks_done=False, exemptions=ex) == "21:30"
    # 特例の終わりの後もノルマ完了で解放のまま → サイトは日付が変わるまで戻らない
    assert policy.next_lock_at("site", at("21:20"), goal_met=False, tasks_done=True, exemptions=ex) == "24:00"
    # 解除と特例が続いている → 両方が終わる時刻
    eu = {"date": DAY, "gates": "site", "start": "18:00", "end": "19:30"}
    assert policy.next_lock_at("site", at("18:10"), goal_met=False, tasks_done=False,
                               eu=eu, exemptions=ex) == "21:30"


# ---------- ワーカー側の読み方（policy.worker_lock_at） ----------
def _gate(updated, **kw):
    return {"date": DAY, "tasks_done": True, "game_unlocked": True, "site_unlocked": True,
            "game_lock_at": "21:00", "site_lock_at": None, "updated": updated, **kw}


def test_worker_lock_at_reads_fresh_gate():
    s = {"gate_today": _gate("2026-11-06 20:49:30")}
    assert policy.worker_lock_at(s, "game", at("20:50")) == at("21:00")
    assert policy.worker_lock_at(s, "site", at("20:50")) is None


def test_worker_lock_at_none_when_locked_or_off_or_stale():
    assert policy.worker_lock_at({"gate_today": _gate("2026-11-06 20:49:30", game_unlocked=False)},
                                 "game", at("20:50")) is None
    s = {"gate_today": _gate("2026-11-06 20:49:30"), "block_enabled": False, "block_off_date": DAY}
    assert policy.worker_lock_at(s, "game", at("20:50")) is None          # 今日はオフ（止めない日）
    assert policy.worker_lock_at({"gate_today": _gate("2026-11-06 20:30:00")}, "game", at("20:50")) is None


def test_worker_lock_at_unlock_window_when_gate_is_stale():
    eu = {"date": DAY, "gates": "game+site", "start": "13:00", "end": "15:00"}
    s = {"emergency_unlock_day": eu}   # 本体が止まっていても、承認された解除の時間帯は解放（worker_unlocked と同じ）
    assert policy.worker_lock_at(s, "site", at("14:50")) == at("15:00")


# ---------- いつ何を出すか（policy.notice_plan） ----------
L = at("21:00")


def test_plan_boundaries():
    shown = set()
    p = policy.notice_plan(L, at("20:49", 59), True, shown)
    assert p["lead"] is None and p["countdown_sec"] is None                # 10分より前は何もしない
    p = policy.notice_plan(L, at("20:50"), True, shown)
    assert p["lead"] == 10 and p["countdown_sec"] is None
    shown.add((L, 10))
    assert policy.notice_plan(L, at("20:52"), True, shown)["lead"] is None  # 同じお知らせは1回だけ
    p = policy.notice_plan(L, at("20:55"), True, shown)
    assert p["lead"] == 5 and p["countdown_sec"] == 300
    shown.add((L, 5))
    p = policy.notice_plan(L, at("20:59", 30), True, shown)
    assert p["lead"] is None and p["countdown_sec"] == 30
    p = policy.notice_plan(L, at("21:00"), True, shown)
    assert p == {"lead": None, "countdown_sec": None, "remaining_sec": None}   # 始まったら消える


def test_plan_started_late_skips_to_5():
    p = policy.notice_plan(L, at("20:57"), True, set())
    assert p["lead"] == 5 and p["countdown_sec"] == 180


def test_plan_not_in_use_shows_nothing():
    for t in (at("20:50"), at("20:55"), at("20:59", 30)):
        assert policy.notice_plan(L, t, False, set()) == {"lead": None, "countdown_sec": None,
                                                           "remaining_sec": None}
    assert policy.notice_plan(None, at("20:55"), True, set())["lead"] is None


# ---------- 本体が gate_today に書く ----------
@pytest.fixture()
def db(empty_db, today):
    s = empty_db
    gate.ensure_gate_defaults(s)
    s.add(models.TodoItem(kind="must", title="ES提出", date=today, enabled=True, created=""))
    s.commit()
    return s


def test_gate_today_has_lock_times(db, today):
    noon = datetime.strptime(f"{today} 12:00", "%Y-%m-%d %H:%M")
    gate.publish_gate(db, noon)
    db.commit()
    gt = crud.get_all_settings(db)["gate_today"]
    assert gt["game_unlocked"] is False and gt["game_lock_at"] is None    # 制限中は時刻なし
    assert gt["site_unlocked"] is False and gt["site_lock_at"] is None
    crud.set_setting(db, "emergency_unlock_day", {"date": today, "gates": "site",
                                                  "start": "00:00", "end": "23:59"})
    db.commit()
    st = gate.publish_gate(db, noon)
    db.commit()
    gt = crud.get_all_settings(db)["gate_today"]
    assert gt["site_unlocked"] is True and gt["site_lock_at"] == "23:59"  # 解除の終わりで戻る
    assert gt["game_unlocked"] is False and gt["game_lock_at"] is None
    assert st["site_unlocked"] is True                                     # 解放の判定そのものは変わらない


# ---------- ワーカーが制限の時刻ちょうどに止める（2026-11-07 依頼者の承認） ----------
def test_worker_locks_exactly_at_21_even_if_gate_is_fresh():
    s = {"gate_today": _gate("2026-11-06 20:59:30")}                    # 本体はまだ「解放」と書いている
    assert policy.worker_unlocked(s, "game", at("20:59", 59)) is True
    assert policy.worker_unlocked(s, "game", at("21:00", 0)) is False
    assert policy.worker_unlocked(s, "site", at("21:00", 0)) is True     # サイトに 21:00 の終わりはない


def test_worker_keeps_exemption_spanning_21():
    # 特例が 19:30〜21:30 → 本体が書く時刻は 21:30。21:00 では止めない
    lock = policy.next_lock_at("game", at("20:59"), goal_met=True, tasks_done=True,
                               exemptions=[{"start": "19:30", "end": "21:30"}])
    assert lock == "21:30"
    s = {"gate_today": _gate("2026-11-06 21:00:00", game_lock_at=lock)}
    assert policy.worker_unlocked(s, "game", at("21:00", 30)) is True
    s = {"gate_today": _gate("2026-11-06 21:29:30", game_lock_at=lock)}
    assert policy.worker_unlocked(s, "game", at("21:29", 59)) is True
    assert policy.worker_unlocked(s, "game", at("21:30", 0)) is False


def test_worker_unlock_window_end_is_exact():
    eu = {"date": DAY, "gates": "site", "start": "13:00", "end": "15:00"}
    lock = policy.next_lock_at("site", at("14:59"), goal_met=False, tasks_done=False, eu=eu)
    assert lock == "15:00"
    gt = _gate("2026-11-06 14:59:30", tasks_done=False, site_lock_at=lock)
    s = {"emergency_unlock_day": eu, "gate_today": gt}
    assert policy.worker_unlocked(s, "site", at("14:59", 59)) is True
    assert policy.worker_unlocked(s, "site", at("15:00", 0)) is False


def test_worker_never_more_permissive_with_lock_at():
    # 判定が「制限中」なら、時刻が何であっても解放しない
    s = {"gate_today": _gate("2026-11-06 20:00:00", game_unlocked=False, game_lock_at="23:00")}
    assert policy.worker_unlocked(s, "game", at("20:00", 30)) is False


# ---------- 日付が変わる 0:00 ----------
def test_midnight_relock_and_notice():
    s = {"gate_today": _gate("2026-11-06 23:59:30", site_lock_at="24:00")}
    midnight = datetime(2026, 11, 7, 0, 0, 0)
    assert policy.worker_lock_at(s, "site", at("23:50")) is None          # 判定の時刻が今より先すぎる（gate_fresh で使わない）
    s = {"gate_today": _gate("2026-11-06 23:49:30", site_lock_at="24:00")}
    assert policy.worker_lock_at(s, "site", at("23:50")) == midnight
    s = {"gate_today": _gate("2026-11-06 23:59:30", site_lock_at="24:00")}
    assert policy.worker_unlocked(s, "site", at("23:59", 59)) is True
    assert policy.worker_unlocked(s, "site", midnight) is False          # 0:00 ちょうど（前の日の判定は使わない）
    assert policy.worker_lock_at(s, "site", midnight) is None
    shown = set()
    p = policy.notice_plan(midnight, at("23:50"), True, shown)
    assert p["lead"] == 10 and p["countdown_sec"] is None
    shown.add((midnight, 10))
    p = policy.notice_plan(midnight, at("23:55"), True, shown)
    assert p["lead"] == 5 and p["countdown_sec"] == 300
    p = policy.notice_plan(midnight, at("23:59", 59), True, shown | {(midnight, 5)})
    assert p["lead"] is None and p["countdown_sec"] == 1
    assert policy.notice_plan(midnight, midnight, True, shown)["remaining_sec"] is None


def test_lock_datetime():
    d = date(2026, 11, 6)
    assert policy.lock_datetime(d, "24:00") == datetime(2026, 11, 7, 0, 0)
    assert policy.lock_datetime(d, "21:00") == at("21:00")
    assert policy.lock_datetime(d, "bad") is None
