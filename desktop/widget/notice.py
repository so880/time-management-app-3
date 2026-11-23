# -*- coding: utf-8 -*-
"""勉強ではない状態の判定のお知らせの受け方（Qt を使わない。テストから直接呼べる）。

本体は /api/widget/command の返事に activity を付けてくる（services/activity.widget_notice）：
  {"id", "kind", "kind_label", "stage", "ask": 記録だけの段階の質問, "block": 本番の全画面の表示, "close_sec"}
- 質問（ask）：小さな吹き出しに「合っていましたか（はい／いいえ）」。フォーカスは取らない。本体が質問を出さなくなったら
  （答えた・時間切れ）消す
- 全画面の表示（block）：同じお知らせは1回だけ出す。閉じられるのは close_sec 秒たってから。タイマーは本体の stop の指示で
  ふつうに止まる（ここでは止めない）
"""

KIND_TEXT = {"phone": "スマホを触っている", "recline": "深くもたれた姿勢"}


class NoticeInbox:
    KEEP_IDS = 32

    def __init__(self):
        self._done = []       # 出し終えたお知らせの番号（質問・全画面とも）
        self.asking = None    # いま出している質問の番号

    def decide(self, notice):
        """お知らせ（dict / None）→ ("ask", お知らせ) / ("block", お知らせ) / ("hide_ask",) / None（何もしない）"""
        if not isinstance(notice, dict) or not notice.get("id"):
            if self.asking is not None:
                self.asking = None
                return ("hide_ask",)
            return None
        nid = str(notice["id"]) + "|" + str(notice.get("stage") or "")
        if notice.get("block"):
            if nid in self._done:
                return None
            self._remember(nid)
            return ("block", notice)
        if notice.get("ask"):
            if nid in self._done:
                return None
            self._remember(nid)
            self.asking = nid
            return ("ask", notice)
        return None

    def answered(self):
        """質問に答えた（吹き出しを消した）"""
        self.asking = None

    def _remember(self, nid):
        self._done = (self._done + [nid])[-self.KEEP_IDS:]


def ask_text(notice):
    """記録だけの段階の質問の文"""
    kind = KIND_TEXT.get(str(notice.get("kind") or ""), "勉強ではない状態")
    return f"いま「{kind}」と判定しました（記録だけ）。合っていましたか？"


def block_texts(notice):
    """本番の全画面の表示の (見出し, 本文)"""
    kind = KIND_TEXT.get(str(notice.get("kind") or ""), "勉強ではない状態")
    title = f"「{kind}」と判定しました"
    body = ("タイマーを止めました。判定した時間は、勉強時間・習慣の時間に数えません。\n"
            "勉強に戻るときは、閉じてからもう一度タイマーを始めてください。")
    return title, body


def close_wait_text(left_sec):
    """閉じられるまでの残りの文（0 以下なら空）"""
    left = int(left_sec + 0.999)
    return f"{left}秒後に閉じられます" if left > 0 else ""
