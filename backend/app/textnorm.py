"""文字の正規化と、名前が似ているかの判定（ここだけに書く）。

- dedup_text：家計の重複判定のキーに入れる「内容」の形（全角半角・大文字小文字・空白の揺れを吸収）。
  money_core.dup_key（API・メール取り込み）と tools/import_card_csv.py（返金の相殺）が使う。
  既存の記録の重複判定に使っているので、結果を変えない（tests/test_money_rules.py で以前の式と同じか確かめている）
- title_key / similar：項目の名前どうしの照合（記号・空白・全角半角・大小文字を除く）。
  Notion の取り込みの「同じものか」の確認・iPhone の課題メモの照合・Notion と Google の同じ予定の判定が使う
"""
import difflib
import re
import unicodedata

SIMILAR_MIN_CONTAIN = 4      # 一方が他方を含むとき、短い方がこれ以上の長さなら「似ている」
SIMILAR_MIN_RATIO = 0.8      # 文字の一致率がこれ以上なら「似ている」

_PUNCT_RE = re.compile(r"[\s・、。,.()（）「」『』【】\[\]〔〕:：/／\-ー〜~!！?？]")


def nfkc(s) -> str:
    return unicodedata.normalize("NFKC", str(s or ""))


def dedup_text(s) -> str:
    """重複判定用：NFKC → 前後の空白を除く → 小文字 → 空白の連続を1つに"""
    return " ".join(nfkc(s).strip().lower().split())


def title_key(s) -> str:
    """名前の照合用：NFKC → 小文字 → 記号・空白を除く"""
    return _PUNCT_RE.sub("", nfkc(s).lower())


def similar(a: str, b: str) -> bool:
    """同じもの・似ているもの：記号・空白・全角半角・大小文字を除いて同じ／一方が他方を含む（短い方が4文字以上）／
    文字の一致率 0.8 以上"""
    x, y = title_key(a), title_key(b)
    if not x or not y:
        return False
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if len(short) >= SIMILAR_MIN_CONTAIN and short in long_:
        return True
    return difflib.SequenceMatcher(None, x, y).ratio() >= SIMILAR_MIN_RATIO
