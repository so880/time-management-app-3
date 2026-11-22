"""家計の計算の小さな共通部品（DB・FastAPI を使わない）。money_api・mail_import・life_briefing・tools が使う。

ここの結果は既存の記録の集計・重複判定に使っているので、式を変えない（tests/test_money_rules.py）。
"""
from collections import Counter

from .textnorm import dedup_text


def dup_key(date: str, amount, detail) -> str:
    """重複判定用のキー「日付|金額|内容」（フロント csv.js の normKey と同じ考え方）。
    内容は全半角・空白・大文字小文字の揺れを吸収して比較する"""
    return f"{date}|{float(amount)}|{dedup_text(detail)}"


class DupCounter:
    """取り込みの重複の数え方（CSV の一括登録・利用通知メールの取り込みで共通。2026-11-08 依頼者の承認でそろえた）。
    登録済みの記録を「日付|金額|内容」ごとに件数で数え、取り込む1件ごとに1つずつ消し込む。
    → 同じ日に同じ店で同じ金額を2回買った記録は、2件とも残る（登録済みが1件なら、もう1件は新しく入る）"""

    def __init__(self, entries):
        self._left = Counter(dup_key(e.date, e.amount, e.detail) for e in entries if e.kind == "spend")

    def already(self, date: str, amount, detail) -> bool:
        """登録済みの記録で説明がつくなら True（その1件を消し込む）。新しい記録なら False"""
        key = dup_key(date, amount, detail)
        if self._left[key] > 0:
            self._left[key] -= 1
            return True
        return False


def monthly_amount(kind: str, amount, plan_months) -> float:
    """月あたりの額（旧 monthlyOf）：サブスク（kind="sub"）は 金額 ÷ 契約の月数、それ以外は金額のまま。
    月数が空・0 のサブスクは金額のまま"""
    if kind == "sub" and (plan_months or 0) > 0:
        return amount / plan_months
    return amount


def monthly_of(r) -> float:
    """記録1件（MoneyEntry）の月あたりの額"""
    return monthly_amount(r.kind, r.amount, r.plan_months)
