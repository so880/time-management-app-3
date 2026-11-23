# -*- coding: utf-8 -*-
"""時間の数え方・表示の書き方（Qt を使わない。テストから直接呼べる）"""
import math
import time


def fmt_clock(secs, pad=False):
    """経過時間の表示。pad=False：25:36 ／ 1:25:36（先頭の 0 を付けない。面・画面のふち）
    pad=True：05:03 ／ 01:25:36（0 で埋める。文の中）"""
    secs = max(0, int(secs))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if pad:
        return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m}:{s:02d}"


def since_text(start_at):
    """始めた時刻の「HH:MM」。始めていなければ空"""
    return time.strftime("%H:%M", time.localtime(start_at)) if start_at else ""


def elapsed_seconds(start_at, now=None):
    """計測の経過秒＝ floor(今 − 始めた時刻)。アプリ（/api/widget/status の started_at）と同じ式"""
    if start_at is None:
        return 0
    now = time.time() if now is None else now
    return max(0, int(math.floor(now - start_at)))


def next_tick_ms(start_at, now=None):
    """次に表示の秒が変わるまでのミリ秒（始めた時刻から数えたちょうどの秒の少しあと）"""
    now = time.time() if now is None else now
    frac = (now - start_at) % 1.0 if start_at is not None else 0.0
    return max(1, int(math.ceil((1.0 - frac) * 1000)) + 10)   # 境目の 10ms あと（アプリは 15ms あとに描き直す）


def record_minutes(elapsed_sec):
    """記録する分数。計測したなら最低1分（1秒未満でも）"""
    minutes = int(elapsed_sec // 60)
    if elapsed_sec > 0 and minutes < 1:
        minutes = 1
    return minutes
