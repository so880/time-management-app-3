"""店名 → カテゴリの推定と、Amazon の見分け方（ここだけに書く）。mail_import・money_api・tools が使う。

画面（frontend/src/screens/money/csv.js の CAT_KEYWORDS）にも同じ考え方の一覧がある（JavaScript なので別に持っている）。
ここの一覧は、メール取り込みの一覧（＝画面と同じ）に、カード明細の取り込みツールで足していた
「モスバ」「えきねっと」「Amazonプライム」を加えたもの。
"""
import re

from .textnorm import nfkc

CAT_KEYWORDS = [
    (re.compile(r"セブン|ｾﾌﾞﾝ|ファミリーマート|ファミマ|ﾌｧﾐﾘ|ローソン|ﾛｰｿﾝ|ミニストップ|デイリーヤマザキ|スーパー|イオン|マルエツ|ライフ|西友|イトーヨーカドー|業務スーパー|オーケー", re.I), "食費"),
    (re.compile(r"マクドナルド|ﾏｸﾄﾞ|モスバーガー|モスバ|ケンタッキー|すき家|吉野家|松屋|サイゼリヤ|ガスト|バーミヤン|くら寿司|スシロー|スターバックス|ｽﾀｰﾊﾞ|ドトール|タリーズ|カフェ|ラーメン|食堂|レストラン|居酒屋|UBER\s*EATS|出前館", re.I), "外食"),
    (re.compile(r"JR|ジェイアール|メトロ|地下鉄|鉄道|電鉄|バス|タクシー|SUICA|ｽｲｶ|PASMO|モバイルスイカ|ETC|高速道路|えきねっと", re.I), "交通"),
    (re.compile(r"マツモトキヨシ|ﾏﾂﾓﾄｷﾖｼ|ウエルシア|スギ薬局|ツルハ|ココカラ|ドラッグ|ダイソー|セリア|キャンドゥ|ニトリ|無印良品|カインズ|ホームセンター", re.I), "日用品"),
    (re.compile(r"書店|ブックオフ|BOOK|紀伊國屋|ジュンク|有隣堂|UDEMY|スクール|講座", re.I), "勉強・自己投資"),
    (re.compile(r"NETFLIX|SPOTIFY|APPLE\s*COM\s*BILL|APPLE\.COM/BILL|GOOGLE|YOUTUBE|AMAZON\s*PRIME|Amazonプライム|PRIME\s*VIDEO|DAZN|HULU|U-NEXT|ニコニコ|携帯|ドコモ|DOCOMO|SOFTBANK|ソフトバンク|楽天モバイル|UQ|電気|ガス|水道|家賃|NHK", re.I), "固定費"),
    (re.compile(r"STEAM|NINTENDO|任天堂|PLAYSTATION|ゲーム|カラオケ|映画|TOHO|イオンシネマ|ライブ|チケット", re.I), "趣味・娯楽"),
    (re.compile(r"ユニクロ|UNIQLO|ジーユー|しまむら|ZOZO|ABCマート", re.I), "衣服"),
    (re.compile(r"病院|クリニック|歯科|調剤|内科|皮膚科|眼科|整骨", re.I), "健康・医療"),
]

# Amazon 系の支出（店名の学習をしない・突き合わせの対象）
AMAZON_RE = re.compile(r"amazon|アマゾン|amzn", re.I)
# 注文履歴との突き合わせの対象（Prime Video の請求も含める）
AMAZON_ORDER_RE = re.compile(r"amazon|アマゾン|amzn|prime\s*video", re.I)
# Amazon Pay（外部サイトの決済。注文履歴には載らない）
AMAZON_PAY_RE = re.compile(r"amazon\s*pay|アマゾンペイ", re.I)
AMAZON_MATCHED_PREFIX = "Amazon: "   # 突き合わせで商品名を付けた記録の内容の先頭


def fallback_category(cats: list) -> str:
    return "その他" if "その他" in cats else (cats[0] if cats else "その他")


def suggest_category(desc: str, shopmap: dict, cats: list) -> str:
    """店名からカテゴリを推定：学習済みの店名（shopmap）→ キーワード → 「その他」"""
    d = str(desc or "").strip()
    if d and shopmap.get(d) in cats:
        return shopmap[d]
    d2 = nfkc(d)
    for regex, cat in CAT_KEYWORDS:
        if (regex.search(d2) or regex.search(d)) and cat in cats:
            return cat
    return fallback_category(cats)


def is_amazon(text: str) -> bool:
    """Amazon 系の支出か（全角・半角の違いは吸収）"""
    return bool(AMAZON_RE.search(nfkc(text)))
