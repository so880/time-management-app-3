# -*- coding: utf-8 -*-
"""⏱ 自動のタイマー（2026-11-19 依頼者の決定）の、小窓の側の決まり（Qt を使わない。テストから直接呼べる）。

本体（services/autotimer）がカメラと PC の様子から「自動で始める・止める」を決め、/api/widget/command で伝える：
  始める：{"start": "自動で計測中", "auto": {"id", "started_at"}}（開始の時刻は本体が決めた時刻にさかのぼる）
  止める：{"stop": true, "auto_stop": 番号}
自動の計測は小窓では記録しない（POST /api/logs を送らない）。本体が区間を決めて保留にし、本人が
「何をしていましたか（勉強／今日の習慣／勉強ではなかった）」に答えるまで何にも数えない。
保留の一覧は GET /api/autotimer/pending、答えは POST /api/autotimer/answer。
指示の返事の auto_rev（保留が変わるたびに増える番号）が変わったら、一覧を読み直す。
質問の吹き出しはフォーカスを取らない（作業中の窓を隠さない・入力を奪わない）。「あとで」で SNOOZE_SEC だけ隠す
"""
TASK_LABEL = "自動で計測中"
RUN_LABEL = "自動・答えるまで数えません"
SNOOZE_SEC = 10 * 60
CHOICE_TEXT = {"study": "勉強", "no": "勉強ではなかった"}


class AutoInbox:
    """保留の一覧の読み直しと、いま聞く1件の選び方"""

    def __init__(self):
        self.rev = None           # 最後に読んだ auto_rev
        self.items = []           # 今日の保留（古い順）
        self.habits = []          # 答えの選択肢にする今日の習慣
        self._snoozed = {}        # 保留の番号 → この時刻まで聞かない

    def rev_changed(self, rev):
        """指示の返事の auto_rev が変わったか（変わっていれば読み直す）"""
        if not isinstance(rev, int) or rev == self.rev:
            return False
        self.rev = rev
        return True

    def update(self, data):
        """GET /api/autotimer/pending の返事を取り込む"""
        if not isinstance(data, dict):
            return
        self.items = [p for p in (data.get("pending") or []) if isinstance(p, dict) and p.get("id")]
        self.habits = [str(h) for h in (data.get("habits") or []) if str(h).strip()]
        ids = {p["id"] for p in self.items}
        self._snoozed = {k: v for k, v in self._snoozed.items() if k in ids}

    def snooze(self, pid, now):
        self._snoozed[pid] = now + SNOOZE_SEC

    def answered(self, pid):
        self.items = [p for p in self.items if p.get("id") != pid]
        self._snoozed.pop(pid, None)

    def to_ask(self, now):
        """いま聞く保留（古いものから。「あとで」にしたものは時間まで飛ばす）。無ければ None"""
        for p in self.items:
            if self._snoozed.get(p["id"], 0) <= now:
                return p
        return None

    def left(self, now):
        """いま聞くもの以外の答え待ちの数"""
        return max(0, len(self.items) - (1 if self.to_ask(now) else 0))


def ask_title(item):
    """「10:05〜10:47 の 42分 を自動で計測しました」"""
    return f"{item.get('start_hm', '')}〜{item.get('end_hm', '')} の {int(item.get('minutes') or 0)}分を自動で計測しました"


def ask_body(item, left=0):
    """止めた理由・数える分の見込み・質問"""
    lines = []
    reason = str(item.get("reason_label") or "")
    if reason:
        lines.append(f"止めた理由：{reason}")
    est = item.get("credited_estimate")
    if isinstance(est, (int, float)) and not isinstance(est, bool):
        lines.append(f"数えるのは席にいた {int(est)}分（答えるまで何にも数えません）")
    lines.append("何をしていましたか？")
    if left:
        lines.append(f"ほかに {left}件 答えを待っています")
    return "\n".join(lines)


def choices(habits):
    """答えのボタン [(表示, choice, 習慣の名前)]：勉強・今日の習慣（それぞれ）・勉強ではなかった"""
    out = [(CHOICE_TEXT["study"], "study", "")]
    out += [(h, "habit", h) for h in habits]
    out.append((CHOICE_TEXT["no"], "no", ""))
    return out


def answer_payload(item, choice, habit=""):
    return {"id": str(item.get("id") or ""), "choice": choice, "habit": habit if choice == "habit" else ""}


def answer_message(choice, habit, reply):
    """答えたあとに面に出す文"""
    mins = 0
    if isinstance(reply, dict) and isinstance(reply.get("credited_minutes"), (int, float)):
        mins = int(reply["credited_minutes"])
    if choice == "no":
        return "勉強ではなかった分として、数えませんでした"
    name = habit if choice == "habit" else "勉強"
    if mins <= 0:
        return f"「{name}」：席にいた分が無いので、数えませんでした"
    return f"「{name}」として {mins}分を数えました"
