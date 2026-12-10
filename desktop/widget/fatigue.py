# -*- coding: utf-8 -*-
"""「疲れた」ボタン（2026-12-03 依頼者の決定 5）の小窓の側の決まり（Qt を使わない。テストから直接呼べる）。

計測中だけ面に出す。押すと本体（POST /api/fatigue）が、いま計測している項目・始めてからの分・その時点の数えた分を
記録する（小窓は何も送らない：本体が計測の様子を知っている）。タイマーは止めない。記録だけで、制限・数え方には使わない。
押したあと UNDO_SEC 秒は同じボタンが「取り消す」になり、押すと DELETE /api/fatigue/{id} で消す。一覧は アプリの その他 › 疲れた
"""
LABEL = "疲れた"
UNDO_LABEL = "取り消す"
UNDO_SEC = 15   # 本体の services/fatigue.UNDO_SEC と同じ（返事の undo_sec があればそちら）
TIP = "どこで疲れたかの記録だけを残します（タイマーは止めません）"


class FatigueMarks:
    """最後に押した「疲れた」の番号と、取り消せる時刻"""

    def __init__(self):
        self.last_id = None
        self.until = 0.0
        self.busy = False   # 本体へ送っている途中（二度押しを送らない）

    def can_undo(self, now):
        return self.last_id is not None and now < self.until

    def label(self, now):
        return UNDO_LABEL if self.can_undo(now) else LABEL

    def action(self, now):
        """押したときにすること：("mark", path) か ("undo", path)。送っている途中なら None"""
        if self.busy:
            return None
        if self.can_undo(now):
            return ("undo", f"/api/fatigue/{int(self.last_id)}")
        return ("mark", "/api/fatigue")

    def marked(self, reply, now):
        """押した返事（本体の mark_dict＋undo_sec）を取り込み、面に出す文を返す"""
        self.busy = False
        if not isinstance(reply, dict) or reply.get("id") is None:
            return "「疲れた」を記録できませんでした"
        self.last_id = reply["id"]
        sec = reply.get("undo_sec")
        self.until = now + (sec if isinstance(sec, (int, float)) and sec > 0 else UNDO_SEC)
        return f"疲れたを記録しました（始めてから {int(reply.get('elapsed_min') or 0)}分）"

    def undone(self, ok):
        self.busy = False
        if ok:
            self.last_id = None
            self.until = 0.0
            return "「疲れた」の記録を取り消しました"
        return "取り消せませんでした（アプリの その他 › 疲れた から消せます）"

    def failed(self, status):
        self.busy = False
        if status == 409:
            return "計測していません（「疲れた」は計測中に押します）"
        return "本体が応答しません（「疲れた」は記録していません）"

    def reset(self):
        """計測を止めた：取り消しの表示を消す（記録はそのまま）"""
        self.last_id = None
        self.until = 0.0
