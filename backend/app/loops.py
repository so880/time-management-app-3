"""裏で動くループの共通の形（Google・Notion・メール・解放判定の更新・バックアップ）。

run_forever(initial_delay, interval, fn)：
  initial_delay 秒待ってから fn() を呼び、その後は interval 秒ごとに呼ぶ。
  fn の失敗は logging.exception で記録して続ける（黙って握りつぶさない・ループは落とさない）。
  間隔は「前回の終わりから interval 秒」（以前の各ループの time.sleep と同じ）。
スレッドの起動は main.py の lifespan で threading.Thread(daemon=True) にそろえている（ここでは起動しない）。
"""
import logging
import time

logger = logging.getLogger(__name__)


def run_forever(initial_delay: float, interval: float, fn, *, name: str = "", sleep=time.sleep,
                max_runs: int | None = None) -> None:
    """fn を繰り返し呼ぶ（max_runs・sleep はテスト用）"""
    label = name or getattr(fn, "__name__", "loop")
    sleep(initial_delay)
    runs = 0
    while max_runs is None or runs < max_runs:
        try:
            fn()
        except Exception:
            logger.exception("裏の処理（%s）に失敗しました（%s 秒後にまた動きます）", label, interval)
        runs += 1
        if max_runs is not None and runs >= max_runs:
            break
        sleep(interval)
