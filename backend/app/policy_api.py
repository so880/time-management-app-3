"""GET /api/policy：画面が使う決まった値を、本体の1か所から返す（読むだけ。秘密は含めない）。

値の置き場所（ここに値を書かない）：
- game_window・exempt_kinds・exempt_margin_min … policy.py（制限のルール）
- short_task_threshold_min・goal_cap・job_statuses・roulette_deadline_days … config.py
集中切れ（SOS）の始まった時刻は本体に保存していない（今日の状態 page="sos" と sos_task だけ）ので返さない。
"""
from fastapi import APIRouter

from . import config, policy

router = APIRouter()


@router.get("/api/policy")
def get_policy() -> dict:
    return {
        "game_window": {"start": policy.GAME_WINDOW["start"], "end": policy.GAME_WINDOW["end"]},
        "exempt_kinds": list(policy.EXEMPT_KINDS),
        "exempt_margin_min": int(policy.EXEMPT_MARGIN_MIN),
        "short_task_threshold_min": int(config.SHORT_TASK_THRESHOLD_MIN),
        "goal_cap": int(config.GOAL_CAP),
        "roulette_deadline_days": int(config.ROULETTE_DEADLINE_DAYS),
        "job_statuses": list(config.JOB_STATUSES),
    }
