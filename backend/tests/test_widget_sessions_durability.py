"""小窓の計測の確認（widget_sessions）が、本体の再起動・長い計測・本体が応答しない間・スマホからの開始で
確かめた時間を失わないことのテスト（2026-11-08 の記録 109：申告183分のうち8分、記録 112：12分のうち11分）。

どのテストも「本体が確かめた時間を超えては記録できない」ことは変えない（途切れの間の時間は数えない）。
"""
import time

import pytest

from app import focus_api, models, schemas, widget_sessions
from app.services import gate

PING = 20


@pytest.fixture()
def db(empty_db, today):
    gate.ensure_gate_defaults(empty_db)
    empty_db.commit()
    return empty_db


def _restart_backend():
    """本体の再起動：メモリ（_cache・押さえ）は消え、DB に commit された内容だけが残る"""
    widget_sessions.reset_cache()


def _pings(db, start: float, end: float, sa: float | None, restart_at: float | None = None,
           down_sec: float = 0.0):
    """start〜end の間、20秒ごとに ping（受け取るたびに commit。widget_api.widget_ping と同じ）。
    restart_at を過ぎたら本体を再起動し、down_sec の間の ping は届かない"""
    t = start
    restarted = False
    while t <= end:
        if restart_at is not None and not restarted and t > restart_at:
            _restart_backend()
            restarted = True
        if restart_at is None or not (restart_at < t <= restart_at + down_sec):
            widget_sessions.observe(db, "時間管理アプリ", now=t, started_at=sa)
            db.commit()
        t += PING


def _log(db, minutes: int, end_at: float) -> int:
    body = schemas.LogBody(content="時間管理アプリ", minutes=minutes, end_at=end_at)
    return focus_api.create_log(body, db)["recorded_minutes"]


def _rows(db):
    return db.query(models.ActivityLog).all()


# ---------- (a) 3時間の計測の途中で本体を再起動 ----------
@pytest.mark.parametrize("offset,down", [(0, 15), (20, 30), (40, 30)])
def test_backend_restart_mid_session_keeps_observed_time(db, offset, down):
    """3時間の計測（20秒ごとの ping）の途中で本体を再起動しても、記録は3時間（180分）。
    以前は保存が60秒ごとで、再起動の直前の最大60秒が消え、途切れが GAP_SEC を超えて別の区間になり、
    その途切れ（約80秒）の分だけ短く記録されていた（178分）。再起動の間に ping が1回届かなくても同じ区間で続く"""
    t0 = time.time() - 3 * 3600 - 5
    widget_sessions.observe(db, "時間管理アプリ", now=t0, started_at=t0)   # 開始の知らせ
    db.commit()
    end = t0 + 3 * 3600
    _pings(db, t0 + PING, end - 1, sa=t0, restart_at=t0 + 5400 + offset + 1, down_sec=down)
    assert widget_sessions.observe_stop(db, now=end)                     # 終了の知らせ（ちょうど3時間）
    db.commit()
    assert _log(db, 180, end) == 180


# ---------- (b) 何時間もの計測：保存しておく区間の数で途中が消えない ----------
def test_long_session_with_many_breaks_is_not_truncated(db):
    """6時間の計測で、10分ごとに ping が70秒途切れる（区間が36個）。以前は区間を30個しか残さず、
    最初の約1時間が押し出されて記録から消えていた。数えるのは区間の長さだけ（途切れの70秒×35は数えない）"""
    t0 = time.time() - 6 * 3600 - 10
    widget_sessions.observe(db, "時間管理アプリ", now=t0, started_at=t0)
    db.commit()
    observed = 0.0
    seg_start = t0
    for k in range(36):
        seg_end = seg_start + 520         # ping は 20 秒ごと（最後の ping が区間の終わり）
        _pings(db, seg_start + (PING if k == 0 else 0), seg_end, sa=t0)
        observed += seg_end - seg_start
        seg_start = seg_end + 70
    end = seg_end
    got = _log(db, 360, end)
    assert got == int((observed + widget_sessions.NET_TOLERANCE_SEC) // 60)
    assert got <= observed / 60 + 1   # 途切れの時間は足していない


def test_long_continuous_session_up_to_cap(db):
    """7時間半つづけた計測は 450 分（1件の上限 480 分以内）"""
    t0 = time.time() - 7.5 * 3600 - 5
    widget_sessions.observe(db, "時間管理アプリ", now=t0, started_at=t0)
    db.commit()
    end = t0 + 7.5 * 3600
    _pings(db, t0 + PING, end - 1, sa=t0)
    widget_sessions.observe_stop(db, now=end)
    db.commit()
    assert _log(db, 450, end) == 450


# ---------- (c) スマホから始めた計測（開始の知らせが約1秒遅れて届く） ----------
def test_phone_started_session_counts_from_widget_start(db):
    """小窓が始めた時刻から本体に開始の知らせが届くまで1.1秒。12分ちょうどで止めた計測は12分（以前は11分）"""
    sa = time.time() - 800
    widget_sessions.observe(db, "AI面接の練習", now=sa + 1.1, started_at=sa)
    db.commit()
    _pings(db, sa + 1.1 + PING, sa + 719, sa=sa)
    end = sa + 720.05                       # 止めた知らせ（小窓の 12:00 の 0.05 秒後に届く）
    assert widget_sessions.observe_stop(db, now=end)
    db.commit()
    assert _log(db, 12, end) == 12


def test_start_latency_is_bounded_and_only_for_first_segment(db):
    """開始の遅れとして数えるのは START_LATENCY_SEC まで。小窓が「30秒前に始めた」と言っても、30秒は数えない"""
    sa = time.time() - 2000
    widget_sessions.observe(db, "数学", now=sa + 30, started_at=sa)
    db.commit()
    _pings(db, sa + 30 + PING, sa + 30 + 600, sa=sa)
    assert widget_sessions.observed_seconds(db, sa + 30 + 600) == 600   # 届いた時刻から（30秒は足さない）


# ---------- (d) 本体が長く応答しなかった間も小窓は同じ計測を続けていた（記録 109 の再現） ----------
def test_backend_stall_does_not_drop_time_observed_before_it(db):
    """08:13:29〜09:49:51 を確かめたあと本体が約80分応答せず、11:09:58〜11:16:47 を確かめた（同じ計測）。
    以前は途切れが CHAIN_GAP_SEC（10分）を超えたため前の96分を捨て、8分（今の式なら6分）だけ記録していた。
    今は確かめた2つの区間の合計（103分）を記録する。応答しなかった80分は確かめていないので数えない"""
    sa = time.time() - 4 * 3600
    widget_sessions.observe(db, "", now=sa, started_at=sa)
    db.commit()
    first_end = sa + 5781.35
    _pings(db, sa + PING, first_end, sa=sa)
    second_start = sa + 5781.35 + 4807
    second_end = second_start + 409.8
    _pings(db, second_start, second_end, sa=sa, restart_at=second_start + 260, down_sec=1)   # 途中で再起動も
    assert widget_sessions.observe_stop(db, now=second_end)
    db.commit()
    observed = widget_sessions.observed_seconds(db, second_end)
    assert 6150 <= observed <= 6200
    got = _log(db, 183, second_end)
    assert got == 103
    assert "183" in _rows(db)[0].note   # 申告との差はメモに残る


def test_segments_of_other_measurements_are_not_joined(db):
    """始めた時刻が違う計測（別の計測）の区間は、途切れが CHAIN_GAP_SEC を超えたら合計しない"""
    now = time.time()
    a = now - 3 * 3600
    widget_sessions.observe(db, "数学", now=a, started_at=a)
    _pings(db, a + PING, a + 1800, sa=a)                   # 30分（記録しないで終えた計測）
    b = a + 1800 + 3600
    widget_sessions.observe(db, "数学", now=b, started_at=b)
    _pings(db, b + PING, b + 1200, sa=b)                   # 1時間後に始めた別の計測 20分
    db.commit()
    assert _log(db, 50, b + 1200) == 20


def test_forged_same_start_cannot_exceed_observed(db):
    """同じ始めた時刻を名乗る ping を1回ずつ何度送っても、確かめた時間（ping の間隔より短い区間は 0）を超えない"""
    sa = time.time() - 5000
    for k in range(40):
        widget_sessions.observe(db, "数学", now=sa + 100 * k + 10, started_at=sa)
        db.commit()
    assert _log(db, 480, sa + 100 * 39 + 10) == 0
