"""画面の操作の記録（UX ログ）の分析：使いにくい所を数字で見つける（2026-12-03）。

読むのは services/uxlog.py が保存した記録（1件＝ dict）だけ。本体の DB・他のモジュールは読まない
（tools/uxlog_report.py からも同じ関数を使う）。

出すもの（build_report）
- screens：画面ごとの押した回数と、押した回数の多い部品（反応までの時間・連打・何も起きない押し）
- heat：画面ごとの熱の図（押した位置とカーソルのいた位置を升目で数える。画面の大きさの違いは割合にそろえる：heat_cell）
- problems：連打・何も起きない押し・エラーの多い所の順位
- flows：よくある操作（goal）までに押した回数とかかった時間（前の操作の完了か、2分以上の間から数える）
- back_forth：開いてすぐ戻る往復／transitions：画面の移り変わり
- scroll：画面ごとのスクロールの深さ／hours：時間帯ごとの押した回数
- suggestions：直すとよさそうな所を、根拠の数字つきで点数の高い順に
"""
from collections import Counter, defaultdict
from datetime import datetime
from statistics import median

HEAT_COLS = 24
HEAT_ROWS = 16
FLOW_IDLE_MS = 120_000          # これより長く何もしなければ、次の操作の流れは新しく数え始める
FLOW_MAX_MS = 10 * 60_000       # これより長い流れは数えない（途中で別のことをしていた）
BACK_FORTH_MS = 8_000           # 開いてからこれより早く戻ったら「すぐ戻る往復」
SLOW_REACT_MS = 800             # 押してから反応までの平均がこれより長いと「遅い」
TOP_N = 8

SCREEN_JA = {
    "home": "ホーム", "life": "今日", "cal": "カレンダー", "money": "マネー", "more": "その他",
    "active": "集中モード", "review": "ふりかえり", "sos": "SOS", "daysetup": "起動画面（やることを決める）",
    "habitlock": "習慣ロック", "phone": "スマホのホーム", "boot": "読み込み中",
}
MORE_JA = {
    "job": "就活", "lock": "制限", "presence": "在席判定・カメラ", "gate": "制限の設定", "gameblock": "ゲームブロック",
    "habits": "習慣", "roulette": "ルーレット項目", "refresh": "気分転換の候補", "timetable": "時間割", "goals": "目標の日付",
    "routine": "勉強できる時間帯", "duration": "勉強1回の長さ", "bgurl": "背景画像のURL", "settings": "設定",
    "uxlog": "操作の記録", "sheet": "やること（シート）", "fatigue": "疲れた",
}
GOAL_JA = {
    "timer_start": "タイマーを始める", "timer_stop": "タイマーを止める", "todo_check": "完了にする",
    "roulette_roll": "ルーレットを回す", "roulette_choose": "項目を選ぶ", "day_setup": "今日を始める",
    "autotimer_answer": "自動タイマーに答える", "assignment_add": "ルーレット項目を足す", "event_add": "予定を足す",
    "money_add": "家計を足す", "review_finish": "ふりかえりを終える", "exemption_request": "特例を申請する",
    "habit_add": "習慣を足す", "focus_finish": "集中モードを終える",
    "sheet_complete": "シートのやることを完了にする", "sheet_ask": "シートの問いに答える",
    "sheet_resolve": "シートの答えが要るものに答える", "sheet_memo": "思考メモを送る", "fatigue_mark": "疲れたを記録する",
}


def screen_ja(s: str) -> str:
    s = str(s or "")
    if s.startswith("more/"):
        return "その他›" + MORE_JA.get(s[5:], s[5:])
    return SCREEN_JA.get(s, s)


def heat_cell(x, y, w, h, cols: int = HEAT_COLS, rows: int = HEAT_ROWS) -> tuple[int, int] | None:
    """画面の中の位置 (x, y)（画面の大きさ w×h）→ 升目 (列, 行)。位置を画面の大きさの割合にしてから升目にする
    （大きさの違う画面の記録を同じ図に重ねられる）。画面の外・大きさが 0 なら None"""
    try:
        x, y, w, h = float(x), float(y), float(w), float(h)
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0 or not (0 <= x <= w) or not (0 <= y <= h):
        return None
    return min(cols - 1, int(x * cols / w)), min(rows - 1, int(y * rows / h))


# 部品に付けた名前（data-ux）の読み方。ここに無い名前はそのまま出す
UX_JA = {
    "home.timer-start": "タイマーの開始", "home.timer-stop": "終了して記録", "home.timer-resume": "続きを始める",
    "home.widget-show": "小窓を表示", "home.open-lock": "制限の画面へ", "home.more": "ほかの操作",
    "home.focus-start": "集中モードを始める", "home.roulette-roll": "ルーレットを回す", "home.roulette-pick": "自分で選んで始める",
    # ホーム 案A「次の1つ」（2026-12-07）
    "home.next-start": "次の1つ：始める", "home.next-reroll": "次の1つ：回し直す", "home.next-refresh": "次の1つ：気分転換で始める",
    "home.tab-todo": "ホームの切り替え：やること", "home.tab-due": "ホームの切り替え：締め切り", "home.tab-sched": "ホームの切り替え：予定",
    "home.todo-done": "やること：完了の丸", "home.todo-undo": "やること：完了を取り消す", "home.todo-fold": "やること：完了したものを表示",
    "home.due-later": "締め切り：先のものへ", "home.due-none": "締め切り：締め切りなしへ",
    "home.stopped-next": "止めた直後：次へ", "home.laststop-close": "本体が止めた知らせ：閉じる",
    "home.todo-more": "やること：ほかの行を全部見る", "home.due-more": "締め切り：ほかの行を全部見る",
    "home.sched-more": "予定：ほかの行を全部見る",
    "sub.back": "戻る", "uxlog.toggle": "記録のオン・オフ", "uxlog.delete": "記録を消す",
    "uxlog.copy-text": "文章をコピー", "uxlog.copy-json": "JSON をコピー",
    "settings.sound": "設定の行：環境音", "settings.bg": "設定の行：背景", "settings.notion": "設定の行：Notion",
    "settings.autotimer": "設定の行：自動のタイマー", "settings.remote": "設定の行：スマホ", "settings.uxlog": "設定の行：操作の記録",
    "settings.history": "設定の行：履歴",
    # シート（2026-12-03 第2段階）・疲れた
    "sheet.start": "シートのやることを開始", "sheet.complete": "シートのやることの完了（シートを開く）",
    "sheet.complete-submit": "完了のシート：完了にする", "sheet.complete-cancel": "完了のシート：やめる",
    "sheet.need-open": "答えが要るものへ", "sheet.ask-done": "シートの問い：終わった", "sheet.ask-notyet": "シートの問い：まだ",
    "sheet.resolve-added": "答え：入っていた", "sheet.resolve-resend": "答え：送る", "sheet.resolve-drop": "答え：送らない",
    "sheet.pending-done": "スマホで完了：完了にする", "sheet.pending-clear": "スマホで完了：まだ",
    "sheet.time": "かけた時間を見る", "sheet.link": "記録をやることに付ける", "sheet.memo-send": "思考メモを送る",
    "sheet.reload": "シートを読み直す", "gcal.sheet-reload": "設定：シートを読み直す", "gcal.sheet-cap-save": "設定：1日の上限を保存",
    "fatigue.mark": "疲れた", "fatigue.undo": "疲れたの取り消し", "fatigue.delete": "疲れたの記録を消す",
}


def ux_label(name: str) -> str:
    if name in UX_JA:
        return UX_JA[name]
    head, _, rest = name.partition(".")
    if head == "peek" and rest:
        return f"タブ「{SCREEN_JA.get(rest, rest)}」"
    if head == "more" and rest:
        return f"その他の面「{MORE_JA.get(rest, rest)}」"
    return name


def element_label(ev: dict) -> str:
    """押した部品の見分け：data-ux（読み方があれば日本語）→ クラスの短い道 → 役割 → タグ（表示の文は記録しない）"""
    if ev.get("ux"):
        return ux_label(str(ev["ux"]))
    for k in ("cls", "role", "tag"):
        v = ev.get(k)
        if v:
            return str(v)
    return "?"


def _sec(ms: float) -> str:
    return f"{ms / 1000:.1f}"


def _empty_grid(cols: int, rows: int) -> list[list[int]]:
    return [[0] * cols for _ in range(rows)]


def build_report(events: list[dict], period: dict | None = None) -> dict:
    evs = sorted((e for e in events if isinstance(e, dict)), key=lambda e: (str(e.get("sid", "")), e.get("t", 0)))
    clicks = [e for e in evs if e.get("k") == "click"]

    # ---- 画面ごと・部品ごと ----
    per_el: dict[tuple[str, str], dict] = {}
    screen_clicks: Counter = Counter()
    for e in clicks:
        s = e.get("s", "?")
        key = (s, element_label(e))
        screen_clicks[s] += 1
        d = per_el.setdefault(key, {"screen": s, "el": key[1], "clicks": 0, "reacts": [], "rage_bursts": 0,
                                    "rage_clicks": 0, "dead": 0, "no_react": 0, "priv": bool(e.get("priv"))})
        d["clicks"] += 1
        r = e.get("react")
        if isinstance(r, (int, float)):
            d["reacts"].append(r)
        elif e.get("ia") is not False:
            d["no_react"] += 1
        rage = e.get("rage") or 0
        if rage >= 3:
            d["rage_clicks"] += 1
        if rage == 3:
            d["rage_bursts"] += 1
        if e.get("dead"):
            d["dead"] += 1

    def el_view(d: dict) -> dict:
        reacts = d["reacts"]
        return {"screen": d["screen"], "screen_ja": screen_ja(d["screen"]), "el": d["el"], "clicks": d["clicks"],
                "avg_react_ms": round(sum(reacts) / len(reacts)) if reacts else None, "reacted": len(reacts),
                "no_react": d["no_react"], "rage_bursts": d["rage_bursts"], "rage_clicks": d["rage_clicks"],
                "dead": d["dead"]}

    els = [el_view(d) for d in per_el.values()]
    screens = []
    for s, n in screen_clicks.most_common():
        top = sorted((x for x in els if x["screen"] == s), key=lambda x: -x["clicks"])[:TOP_N]
        screens.append({"screen": s, "screen_ja": screen_ja(s), "clicks": n, "top": top})

    # ---- 熱の図 ----
    heat: dict[str, dict] = {}

    ratios: dict[str, list[float]] = defaultdict(list)   # 画面の横÷縦（熱の図を同じ形で描くため）

    def grid_of(s: str) -> dict:
        return heat.setdefault(s, {"screen_ja": screen_ja(s), "cols": HEAT_COLS, "rows": HEAT_ROWS,
                                   "clicks": _empty_grid(HEAT_COLS, HEAT_ROWS),
                                   "moves": _empty_grid(HEAT_COLS, HEAT_ROWS)})
    for e in evs:
        if e.get("k") in ("click", "moves") and isinstance(e.get("w"), (int, float)) and isinstance(e.get("h"), (int, float)) \
                and e["h"] > 0:
            ratios[e.get("s", "?")].append(e["w"] / e["h"])
        if e.get("k") == "click":
            c = heat_cell(e.get("x"), e.get("y"), e.get("w"), e.get("h"))
            if c:
                grid_of(e.get("s", "?"))["clicks"][c[1]][c[0]] += 1
        elif e.get("k") == "moves":
            for p in e.get("pts") or []:
                if isinstance(p, list) and len(p) == 2:
                    c = heat_cell(p[0], p[1], e.get("w"), e.get("h"))
                    if c:
                        grid_of(e.get("s", "?"))["moves"][c[1]][c[0]] += 1
    for s, h in heat.items():
        h["aspect"] = round(median(ratios[s]), 3) if ratios[s] else round(HEAT_COLS / HEAT_ROWS, 3)

    # ---- 困りごとの順位 ----
    rage = sorted(({"screen": x["screen"], "screen_ja": x["screen_ja"], "el": x["el"], "bursts": x["rage_bursts"],
                    "clicks": x["rage_clicks"]} for x in els if x["rage_bursts"]), key=lambda x: -x["bursts"])
    dead = sorted(({"screen": x["screen"], "screen_ja": x["screen_ja"], "el": x["el"], "count": x["dead"]}
                   for x in els if x["dead"]), key=lambda x: -x["count"])
    err_count: Counter = Counter()
    for e in evs:
        if e.get("k") == "error":
            err_count[(e.get("s", "?"), e.get("kind", ""), e.get("status"), e.get("method", ""), e.get("path", ""))] += 1
    errors = [{"screen": k[0], "screen_ja": screen_ja(k[0]), "kind": k[1], "status": k[2], "method": k[3],
               "path": k[4], "count": n} for k, n in err_count.most_common()]
    slow = sorted((x for x in els if x["avg_react_ms"] is not None and x["reacted"] >= 3
                   and x["avg_react_ms"] > SLOW_REACT_MS), key=lambda x: -x["avg_react_ms"])

    # ---- 操作の流れ・往復・移り変わり（端末の画面ごと＝ sid ごと） ----
    by_sid: dict[str, list[dict]] = defaultdict(list)
    for e in evs:
        by_sid[str(e.get("sid", ""))].append(e)
    flow_raw: dict[str, list[tuple[int, int]]] = defaultdict(list)
    bf: Counter = Counter()
    trans: Counter = Counter()
    for seq in by_sid.values():
        flow_clicks: list[int] = []
        last_t = None
        prev_screen_ev = None
        for e in seq:
            t = e.get("t", 0)
            if last_t is not None and t - last_t > FLOW_IDLE_MS:
                flow_clicks = []
            last_t = t
            k = e.get("k")
            if k == "click":
                flow_clicks.append(t)
            elif k == "goal":
                if flow_clicks and t - flow_clicks[0] <= FLOW_MAX_MS:
                    flow_raw[e.get("name", "?")].append((len(flow_clicks), t - flow_clicks[0]))
                flow_clicks = []
            elif k == "screen":
                frm = e.get("from")
                if frm:
                    trans[(frm, e.get("s"))] += 1
                if (prev_screen_ev is not None and frm and e.get("s") == prev_screen_ev.get("from")
                        and t - prev_screen_ev.get("t", 0) <= BACK_FORTH_MS):
                    bf[(prev_screen_ev.get("s"), e.get("s"))] += 1
                prev_screen_ev = e
    flows = []
    for name, rows in flow_raw.items():
        secs = [ms / 1000 for _, ms in rows]
        flows.append({"goal": name, "label": GOAL_JA.get(name, name), "count": len(rows),
                      "avg_clicks": round(sum(n for n, _ in rows) / len(rows), 1),
                      "max_clicks": max(n for n, _ in rows),
                      "median_sec": round(median(secs), 1), "max_sec": round(max(secs), 1)})
    flows.sort(key=lambda f: -f["count"])
    back_forth = [{"visited": a, "visited_ja": screen_ja(a), "back_to": b, "back_to_ja": screen_ja(b), "count": n}
                  for (a, b), n in bf.most_common()]
    transitions = [{"from": a, "to": b, "from_ja": screen_ja(a), "to_ja": screen_ja(b), "count": n}
                   for (a, b), n in trans.most_common(15)]

    # ---- スクロール・時間帯 ----
    depth: dict[str, list[float]] = defaultdict(list)
    for e in evs:
        if e.get("k") == "scroll" and isinstance(e.get("depth"), (int, float)):
            depth[e.get("s", "?")].append(float(e["depth"]))
    scroll = sorted(({"screen": s, "screen_ja": screen_ja(s), "avg_depth": round(sum(v) / len(v), 2), "count": len(v)}
                     for s, v in depth.items()), key=lambda x: x["avg_depth"])
    hours = [0] * 24
    for e in clicks:
        try:
            hours[datetime.fromtimestamp(e.get("t", 0) / 1000).hour] += 1
        except (OverflowError, OSError, ValueError, TypeError):
            pass

    report = {
        "period": period or {},
        "totals": {"events": len(evs), "clicks": len(clicks), "sessions": len(by_sid),
                   "errors": sum(err_count.values())},
        "screens": screens, "heat": heat,
        "problems": {"rage": rage, "dead": dead, "errors": errors, "slow": slow},
        "flows": flows, "back_forth": back_forth, "transitions": transitions, "scroll": scroll, "hours": hours,
    }
    report["suggestions"] = suggestions(report, els)
    return report


def suggestions(report: dict, els: list[dict]) -> list[dict]:
    """直すとよさそうな所（点数の高い順）。どれも根拠の数字（evidence）と、試す直し方（hint）を付ける"""
    out = []
    for x in els:
        score = 0.0
        parts, hints = [], []
        slow = x["avg_react_ms"] is not None and x["reacted"] >= 3 and x["avg_react_ms"] > SLOW_REACT_MS
        if slow:
            score += (x["avg_react_ms"] - SLOW_REACT_MS) / 400
            parts.append(f"押してから反応まで平均 {_sec(x['avg_react_ms'])} 秒（{x['reacted']} 回）")
            hints.append("押したらすぐ見た目を変え（押した印・読み込み中）、本体の返事は後で反映する")
        if x["rage_bursts"]:
            score += 3 * x["rage_bursts"]
            parts.append(f"連打 {x['rage_bursts']} 回")
            hints.append("押したことが分かる反応をすぐ出す・押せる範囲を広げる")
        if x["dead"] >= 2:
            score += 2 * x["dead"]
            parts.append(f"押しても何も起きない（押せる部品ではない所）{x['dead']} 回")
            hints.append("押せそうに見えるなら押せるようにする（または押せそうに見せない）")
        if x["no_react"] >= 3 and x["no_react"] >= x["clicks"] / 2:
            score += x["no_react"] * 0.5
            parts.append(f"押しても 3 秒以内に画面が変わらない {x['no_react']} 回（計 {x['clicks']} 回）")
            hints.append("押した結果が見えるようにする（トースト・状態の表示）")
        if not parts:
            continue
        out.append({"score": round(score, 1), "type": "element", "screen": x["screen"], "el": x["el"],
                    "text": f"{x['screen_ja']}の「{x['el']}」は、" + "・".join(parts),
                    "hint": "／".join(dict.fromkeys(hints)), "evidence": x})
    for e in report["problems"]["errors"]:
        where = f"{e['method']} {e['path']}".strip() if e["kind"] == "api" else "画面のエラー"
        status = f" が {e['status']} を返した" if e.get("status") is not None else ""
        out.append({"score": round(2.0 * e["count"], 1), "type": "error", "screen": e["screen"], "el": where,
                    "text": f"{e['screen_ja']}で「{where}」{status}（{e['count']} 回）",
                    "hint": "断られる操作なら、押す前に押せない理由を見せる／失敗したら理由を出す", "evidence": e})
    for f in report["flows"]:
        if f["count"] >= 2 and (f["avg_clicks"] >= 4 or f["median_sec"] >= 20):
            score = max(0.0, f["avg_clicks"] - 3) + f["median_sec"] / 10
            out.append({"score": round(score, 1), "type": "flow", "screen": "", "el": f["label"],
                        "text": f"「{f['label']}」までに平均 {f['avg_clicks']} 回押し・中央値 {f['median_sec']} 秒（{f['count']} 回）",
                        "hint": "よく使う画面に近道を置く・手順を減らす", "evidence": f})
    for b in report["back_forth"]:
        if b["count"] >= 3:
            out.append({"score": float(b["count"]), "type": "back_forth", "screen": b["visited"], "el": "",
                        "text": f"「{b['visited_ja']}」を開いてすぐ「{b['back_to_ja']}」へ戻る往復 {b['count']} 回",
                        "hint": "開く前に中身が分かるようにする・探している物が別の画面にないか確かめる", "evidence": b})
    out.sort(key=lambda s: -s["score"])
    return out[:20]


def _heat_ascii(grid: list[list[int]]) -> list[str]:
    mx = max((max(r) for r in grid), default=0)
    if mx == 0:
        return []
    shades = " .:-=+*#%@"
    return ["|" + "".join(shades[min(9, round(v * 9 / mx))] for v in row) + "|" for row in grid]


def report_text(rep: dict, heat_screens: int = 2) -> str:
    """人と AI が読む文章（JSON は build_report の戻り値をそのまま）"""
    L = []
    p = rep.get("period") or {}
    t = rep["totals"]
    L.append(f"# 操作の記録の分析 {p.get('from', '')}〜{p.get('to', '')}")
    L.append(f"押した {t['clicks']} 回・記録 {t['events']} 件・画面を開いた回数 {t['sessions']}・エラー {t['errors']} 件")
    L.append("")
    L.append("## 直すとよさそうな所（点数の高い順）")
    if not rep["suggestions"]:
        L.append("（目立つ困りごとはまだありません。しばらく使ってから見てください）")
    for i, s in enumerate(rep["suggestions"], 1):
        L.append(f"{i}. [{s['score']}] {s['text']}")
        L.append(f"   試す直し方：{s['hint']}")
    L.append("")
    L.append("## 画面ごとの押した回数の多い部品")
    for sc in rep["screens"]:
        L.append(f"- {sc['screen_ja']}（{sc['clicks']} 回）")
        for x in sc["top"]:
            r = f"・反応 平均 {_sec(x['avg_react_ms'])} 秒" if x["avg_react_ms"] is not None else ""
            extra = (f"・連打 {x['rage_bursts']}" if x["rage_bursts"] else "") + (f"・何も起きない {x['dead']}" if x["dead"] else "")
            L.append(f"    {x['el']}：{x['clicks']} 回{r}{extra}")
    L.append("")
    L.append("## よくある操作の流れ")
    for f in rep["flows"]:
        L.append(f"- {f['label']}：{f['count']} 回・平均 {f['avg_clicks']} 回押し（最大 {f['max_clicks']}）・中央値 {f['median_sec']} 秒")
    if rep["back_forth"]:
        L.append("")
        L.append("## 開いてすぐ戻る往復")
        for b in rep["back_forth"][:10]:
            L.append(f"- {b['visited_ja']} → すぐ {b['back_to_ja']}：{b['count']} 回")
    if rep["problems"]["errors"]:
        L.append("")
        L.append("## エラー")
        for e in rep["problems"]["errors"][:10]:
            L.append(f"- {e['screen_ja']}：{e['kind']} {e.get('method', '')} {e.get('path', '')} {e.get('status', '')}（{e['count']} 回）")
    if rep["scroll"]:
        L.append("")
        L.append("## スクロールの深さ（浅い順。1.0 = 一番下まで）")
        for s in rep["scroll"]:
            L.append(f"- {s['screen_ja']}：平均 {s['avg_depth']}（{s['count']} 回）")
    L.append("")
    L.append("## 時間帯ごとの押した回数")
    L.append(" ".join(f"{h}時:{n}" for h, n in enumerate(rep["hours"]) if n) or "（なし）")
    heats = sorted(rep["heat"].items(), key=lambda kv: -sum(map(sum, kv[1]["clicks"])))[:heat_screens]
    for s, h in heats:
        rows = _heat_ascii(h["clicks"])
        if rows:
            L.append("")
            L.append(f"## 熱の図（押した位置）：{h['screen_ja']}（横 {h['cols']}×縦 {h['rows']}。濃いほど多い）")
            L.extend(rows)
    return "\n".join(L) + "\n"
