"""ライフ（生活ログ）機能の API の入り口（FastAPI公式の APIRouter 方式）。

機能ごとのモジュールに分けてあり、ここではそれぞれの router をまとめて main.py に渡す。
- life_days        … 祝日・曜日振替（day_info）と共通の定数（API なし）
- life_briefing    … 今日のブリーフィング・AI の今日のプラン・週間予定のコピペ用テキスト
- life_habits      … 習慣の一覧・登録・削除・履歴（/api/habits）
- life_stats       … 最近の傾向・平均勉強時間・日次サマリー・週次レポート
- life_schedule    … 時間割・休講・曜日振替
- life_events      … 単発予定・手入力の実績
- life_assignments … ルーレット項目（assignments）・毎週の課題
- life_pc          … PC使用セッション（pc_tracker.py から）
- life_calendar    … 月カレンダー・1日分まとめ（/api/life/day）

関数・定数はそれぞれのモジュールから直接読む（例 life_days.day_info・life_assignments.due_items）。
"""
from fastapi import APIRouter

from . import (life_assignments, life_briefing, life_calendar, life_events, life_habits, life_pc,
               life_schedule, life_stats)

router = APIRouter()
# 登録の順番は分ける前の life_api.py で最初に出てくる順に合わせている
# （同じ URL・同じメソッドのルートは無いので、順番で動きは変わらない）
for _module in (life_briefing, life_habits, life_stats, life_schedule, life_events,
                life_assignments, life_pc, life_calendar):
    router.include_router(_module.router)
