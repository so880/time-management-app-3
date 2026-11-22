"""ルーレットの2段階（2026-11-08 依頼者の決定）のテスト：
1段目「締め切り」＝期限切れ〜今日から7日後（その日を含む）／空なら2段目「長期」＝8日以上先・期限なし（＋TOEIC模擬試験）。
今日の必須の未完了があれば、従来どおりそこからだけ。段階の中の重み（重点・期限）は従来どおり"""
from app import config, logic, policy_api


def test_stage_boundaries_use_one_constant():
    assert config.ROULETTE_DEADLINE_DAYS == 7
    assert logic.roulette_stage(-3) == 1 and logic.roulette_stage(0) == 1 and logic.roulette_stage(7) == 1
    assert logic.roulette_stage(8) == 2 and logic.roulette_stage(None) == 2
    assert policy_api.get_policy()["roulette_deadline_days"] == 7


def test_deadline_stage_first_with_weights():
    items = [("期限切れ", False, -2), ("7日後", False, 7), ("8日後", True, 8), ("期限なし", True, None)]
    pool = logic.get_pool({}, mock_exam_done=False, items=items)
    assert set(pool) == {"期限切れ", "7日後"}                    # 長期・模試は出ない
    assert pool.count("期限切れ") == 3 and pool.count("7日後") == 1   # 段階の中は期限の重み


def test_long_term_stage_when_no_deadline_items():
    items = [("8日後", True, 8), ("期限なし", False, None)]
    pool = logic.get_pool({}, mock_exam_done=False, items=items)
    assert set(pool) == {"8日後", "期限なし", "TOEIC模擬試験(2時間)"}
    assert pool.count("8日後") == 3 and pool.count("期限なし") == 1   # 重点×3


def test_must_still_comes_first():
    assert logic.get_pool({}, False, must=["ES"], items=[("期限切れ", False, -1)]) == ["ES"]


def test_empty_pool_message():
    assert logic.get_pool({}, mock_exam_done=True, items=[])[0].startswith("（勉強項目がありません")
