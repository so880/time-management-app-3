# -*- coding: utf-8 -*-
"""タスクの一覧（必須・習慣・ルーレット項目）の作り方と、タスクを選ぶ板の行（Qt を使わない）"""

DEFAULT_TASK = "勉強"   # 「あとで決める」で何も選ばなかったときの記録の名前

# 板のまとまり（見出し, 一覧のキー）
GROUPS = [("必須", "mustdo"), ("習慣", "habits"), ("ルーレット項目", "roulette")]


def _need_minutes(row):
    """習慣の目標の分数。本体が決めた need_minutes だけを使う（小窓では計算しない。
    古い本体で欄が無いときは目標を出さない）"""
    v = row.get("need_minutes")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return max(0, int(v))


def collect_tasks(today, assignments):
    """本体の返事から小窓の一覧を作る。
    today：GET /api/todo/today の返事（取れなかったら None）／assignments：GET /api/assignments の返事（同じく None）。
    片方が取れなくても、もう片方は出す。同じ名前は先に出たまとまりにだけ置く。
    habit_minutes：習慣の名前 → この計測の目標の分数＝今日あと何分で完了か
      （本体の need_minutes − done_minutes。習慣は今日の計測の合計で完了になるため。2026-11-08 依頼者の決定）。
      完了済み（level full・残り 0）の習慣は入れない。done_minutes が無い古い本体なら need_minutes"""
    mustdo, roulette, habits = [], [], []
    habit_minutes = {}
    # 今日の必須（未完了）・今日の習慣・週単位
    if isinstance(today, dict):
        for m in today.get("must") or []:
            if isinstance(m, dict) and not m.get("checked") and m.get("title") and m["title"] not in mustdo:
                mustdo.append(m["title"])
        for h in (today.get("habits") or []) + (today.get("periodic") or []):
            t = h.get("title") if isinstance(h, dict) else None
            if t and t not in habits and t not in mustdo:
                habits.append(t)
        for h in today.get("habits") or []:
            if isinstance(h, dict) and h.get("title"):
                if h.get("level") == "full":
                    continue   # 今日はもう完了している
                mins = _need_minutes(h)
                done = h.get("done_minutes")
                if isinstance(done, (int, float)) and not isinstance(done, bool):
                    mins = max(0, mins - int(done))
                if mins > 0:
                    habit_minutes[h["title"]] = mins
    # ルーレット項目（未完了・有効のみ。重点を先に）
    if isinstance(assignments, list):
        rows = [a for a in assignments if isinstance(a, dict) and not a.get("done") and a.get("enabled", True)]
        for a in sorted(rows, key=lambda x: (not x.get("focus"), x.get("id", 0))):
            t = a.get("title")
            if t and t not in roulette and t not in mustdo:
                roulette.append(t)
    return {"mustdo": mustdo, "roulette": roulette, "habits": habits, "habit_minutes": habit_minutes}


def build_pick_rows(tasks, query, mode):
    """板の行。{"kind": "head"|"item"|"free"|"empty", "label", "value"}。
    mode は "choose"（開始前に選ぶ）／"record"（終了時に何をやったか選ぶ）。
    検索は大文字・小文字を区別しない部分一致。一致する名前がないときは自由記入の行を先頭に出す"""
    tasks = tasks if isinstance(tasks, dict) else {}
    q = (query or "").strip()
    ql = q.lower()
    rows = []
    names = [n for _t, key in GROUPS for n in (tasks.get(key) or [])]
    if q and not any(n.lower() == ql for n in names):
        rows.append({"kind": "free", "value": q,
                     "label": f"「{q}」で始める" if mode == "choose" else f"「{q}」として記録"})
    if mode == "choose" and not q:
        rows.append({"kind": "item", "value": None, "label": "あとで決める（終わってから選ぶ）"})
    any_item = False
    for title, key in GROUPS:
        hits = [n for n in (tasks.get(key) or []) if not q or ql in n.lower()]
        if hits:
            rows.append({"kind": "head", "label": title, "value": None})
            rows += [{"kind": "item", "value": n, "label": n} for n in hits]
            any_item = True
    if not any_item and not q:
        rows.append({"kind": "empty", "label": "今日のタスクはありません。上の欄に入力できます", "value": None})
    return rows
