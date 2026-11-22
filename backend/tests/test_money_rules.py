"""家計の共通部品（money_core・money_rules・textnorm）が、以前の各所の書き方と同じ結果になるか。

重複判定のキー（dup_key・norm_desc）と月あたりの額は既存の記録の判定・集計に使うので、以前の式と1文字も違わないことを
代表的な文字列で確かめる。カテゴリの推定は、以前のメール取り込みの一覧とツールの一覧の和にしたので、
メール取り込みで結果が変わるのは「モスバ」「えきねっと」「Amazonプライム」を含む店名だけ。
"""
import re
import unicodedata

import pytest

from app import money_core, money_rules, textnorm

SAMPLES = [
    "", None, "  ", "ＡＭＡＺＯＮ．ＣＯ．ＪＰ", "Amazon.co.jp", "ｾﾌﾞﾝｲﾚﾌﾞﾝ　新宿店", "セブン-イレブン  新宿",
    "スターバックス\tコーヒー", "ＵＢＥＲ　ＥＡＴＳ", "uber eats", "モスバ 渋谷", "えきねっと", "Amazonプライム会費",
    "ＪＲ東日本　モバイルＳｕｉｃａ", "ﾏﾂﾓﾄｷﾖｼ", "Netflix.com", "APPLE COM BILL", "病院", "ユニクロ　銀座",
    "全角スペース　２つ　　", "Ⅰ①㈱", "ＡＢＣ－ｍａｒｔ", "　前後　", "Ｓｔｅａｍ Ｇａｍｅｓ", 12345,
]


# ---- 以前の書き方（比べるための写し） ----
def old_dup_key(date, amount, detail):          # money_api._dup_key（変更前）
    d = unicodedata.normalize("NFKC", str(detail or "")).strip().lower()
    d = " ".join(d.split())
    return f"{date}|{float(amount)}|{d}"


def old_norm_desc(s):                            # tools/import_card_csv.norm_desc（変更前）
    d = unicodedata.normalize("NFKC", str(s or "")).strip().lower()
    return " ".join(d.split())


OLD_MAIL_KEYWORDS = [   # mail_import.CAT_KEYWORDS（変更前。画面の csv.js と同じ）
    (re.compile(r"セブン|ｾﾌﾞﾝ|ファミリーマート|ファミマ|ﾌｧﾐﾘ|ローソン|ﾛｰｿﾝ|ミニストップ|デイリーヤマザキ|スーパー|イオン|マルエツ|ライフ|西友|イトーヨーカドー|業務スーパー|オーケー", re.I), "食費"),
    (re.compile(r"マクドナルド|ﾏｸﾄﾞ|モスバーガー|ケンタッキー|すき家|吉野家|松屋|サイゼリヤ|ガスト|バーミヤン|くら寿司|スシロー|スターバックス|ｽﾀｰﾊﾞ|ドトール|タリーズ|カフェ|ラーメン|食堂|レストラン|居酒屋|UBER\s*EATS|出前館", re.I), "外食"),
    (re.compile(r"JR|ジェイアール|メトロ|地下鉄|鉄道|電鉄|バス|タクシー|SUICA|ｽｲｶ|PASMO|モバイルスイカ|ETC|高速道路", re.I), "交通"),
    (re.compile(r"マツモトキヨシ|ﾏﾂﾓﾄｷﾖｼ|ウエルシア|スギ薬局|ツルハ|ココカラ|ドラッグ|ダイソー|セリア|キャンドゥ|ニトリ|無印良品|カインズ|ホームセンター", re.I), "日用品"),
    (re.compile(r"書店|ブックオフ|BOOK|紀伊國屋|ジュンク|有隣堂|UDEMY|スクール|講座", re.I), "勉強・自己投資"),
    (re.compile(r"NETFLIX|SPOTIFY|APPLE\s*COM\s*BILL|APPLE\.COM/BILL|GOOGLE|YOUTUBE|AMAZON\s*PRIME|PRIME\s*VIDEO|DAZN|HULU|U-NEXT|ニコニコ|携帯|ドコモ|DOCOMO|SOFTBANK|ソフトバンク|楽天モバイル|UQ|電気|ガス|水道|家賃|NHK", re.I), "固定費"),
    (re.compile(r"STEAM|NINTENDO|任天堂|PLAYSTATION|ゲーム|カラオケ|映画|TOHO|イオンシネマ|ライブ|チケット", re.I), "趣味・娯楽"),
    (re.compile(r"ユニクロ|UNIQLO|ジーユー|しまむら|ZOZO|ABCマート", re.I), "衣服"),
    (re.compile(r"病院|クリニック|歯科|調剤|内科|皮膚科|眼科|整骨", re.I), "健康・医療"),
]
OLD_TOOL_EXTRA = ("モスバ", "えきねっと", "Amazonプライム")   # ツールにだけあった言葉


def old_suggest(desc, shopmap, cats, keywords):
    d = str(desc or "").strip()
    if d and shopmap.get(d) in cats:
        return shopmap[d]
    d2 = unicodedata.normalize("NFKC", d)
    for regex, cat in keywords:
        if (regex.search(d2) or regex.search(d)) and cat in cats:
            return cat
    return "その他" if "その他" in cats else (cats[0] if cats else "その他")


CATS = ["食費", "外食", "日用品", "交通", "勉強・自己投資", "趣味・娯楽", "衣服", "健康・医療", "交際費", "固定費", "その他"]


@pytest.mark.parametrize("s", SAMPLES)
def test_dedup_keys_unchanged(s):
    for date, amount in (("2026-11-08", 1200), ("2026-01-31", 99.5), ("", "300")):
        assert money_core.dup_key(date, amount, s) == old_dup_key(date, amount, s)
    assert textnorm.dedup_text(s) == old_norm_desc(s)


@pytest.mark.parametrize("s", SAMPLES)
def test_category_same_as_mail_except_added_words(s):
    new = money_rules.suggest_category(s, {}, CATS)
    old = old_suggest(s, {}, CATS, OLD_MAIL_KEYWORDS)
    text = unicodedata.normalize("NFKC", str(s or ""))
    if any(w in text for w in OLD_TOOL_EXTRA):
        assert new != "その他"     # 以前メール側では拾えなかった言葉
    else:
        assert new == old


def test_category_learned_shop_and_fallback():
    assert money_rules.suggest_category("ある店", {"ある店": "交際費"}, CATS) == "交際費"
    assert money_rules.suggest_category("ある店", {"ある店": "消えたカテゴリ"}, CATS) == "その他"
    assert money_rules.suggest_category("謎", {}, ["食費"]) == "食費"
    assert money_rules.suggest_category("謎", {}, []) == "その他"


def test_amazon_rules():
    assert money_rules.is_amazon("ＡＭＡＺＯＮ．ＣＯ．ＪＰ")
    assert money_rules.is_amazon("＊アマゾン")
    assert money_rules.is_amazon("AMZN Mktp")
    assert not money_rules.is_amazon("ユニクロ")
    assert money_rules.AMAZON_ORDER_RE.search("PRIME VIDEO")
    assert money_rules.AMAZON_PAY_RE.search("amazon pay 某サイト")


class _E:
    def __init__(self, kind, amount, plan_months):
        self.kind, self.amount, self.plan_months = kind, amount, plan_months


@pytest.mark.parametrize("kind,amount,months", [
    ("sub", 12000, 12), ("sub", 980, 1), ("sub", 500, None), ("sub", 500, 0), ("spend", 700, None),
    ("spend", 700, 3), ("wish", 5000, None),
])
def test_monthly_unchanged(kind, amount, months):
    e = _E(kind, amount, months)
    old_monthly_of = e.amount / e.plan_months if e.kind == "sub" and (e.plan_months or 0) > 0 else e.amount
    old_judge = e.amount / (e.plan_months or 1) if e.kind == "sub" else e.amount   # 以前の判定（JudgeCache）の式
    assert money_core.monthly_of(e) == old_monthly_of == old_judge


def test_title_matching():
    assert textnorm.similar("A社 ES提出", "a社es提出")
    assert textnorm.similar("時間管理アプリ　コード", "時間管理アプリのコード")
    assert not textnorm.similar("ES", "ESの添削を頼む（B社）")
    assert not textnorm.similar("", "x")
    assert textnorm.title_key("（Ａ社）　面接！") == "a社面接"
