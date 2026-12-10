"""ルーレット（ホームの「次の1つ」）に出すシートの行を選ぶ（読むだけ。2026-12-07 依頼者の決定 4）。

- 入力はシートの画面の形（services/sheet_view.view の返事）。Apps Script は呼ばない
- 出さない行：今日の分が終わった（reached）・済み・完了を送っている最中（sending）・完了を断られた（答えが要る）・
  スマホで完了の保留・ID が重なっている・シートで見つからない・名前が空・いま計測している行
- シートがつながっていない（off・not_set・old_gas）ときは何も出さない（ルーレット項目だけで同じ順に回す）
- その日の写しが古い（day_stale：今日の1段目がまだ決まっていない）ときは、前の日の1段目を②に入れず、今週の段（week）へ回す
- 段の決まりと重みは logic.roulette_candidates。ここはシートの行を段ごとに分けるだけ
ルーレットは解除の条件にも、ゲームの条件にも入らない（services/gate はルーレットを読まない）。
"""
from .. import clock

HIDE_STATES = ("off", "not_set", "old_gas")   # ホームにシートを出さないときと同じ（frontend lib/sheet.js showOnHome）


def _norm(s) -> str:
    return str(s or "").strip().casefold()


def _skip(r: dict, live_names: set[str], live_ids: set[str]) -> bool:
    if not r.get("id") or not str(r.get("name") or "").strip():
        return True
    if r.get("done") or r.get("sending") or r.get("reached") or r.get("complete_refused"):
        return True
    if r.get("pending_done") or r.get("dup") or r.get("missing"):
        return True
    return str(r.get("id")) in live_ids or _norm(r.get("name")) in live_names


def sheet_rows(view: dict | None, live_names=(), live_ids=()) -> dict:
    """{"today": [...], "week": [...], "rest": [...]}（logic.roulette_candidates の sheet）。
    today＝1段目（今日やる分）／week＝2段目（1段目なのにその日の写しに無いものを含む）／rest＝3段目。
    live_names・live_ids：いま計測している項目の名前・シートの ID（出さない）"""
    out = {"today": [], "week": [], "rest": []}
    if not view or view.get("state") in HIDE_STATES:
        return out
    names = {_norm(n) for n in live_names if _norm(n)}
    ids = {str(i) for i in live_ids if i}
    base = clock.parse_date(view.get("today")) or clock.today()
    today_key = "week" if view.get("day_stale") else "today"   # 前の日の写しの1段目は ② に入れない
    for r in view.get("today_tasks") or []:
        if _skip(r, names, ids):
            continue
        out[today_key].append({"id": str(r["id"]), "name": str(r["name"]).strip(), "reasons": list(r.get("reasons") or []),
                             "today_min": r.get("today_min"), "per_day": r.get("per_day"),
                             "days_left": clock.days_until(r.get("due"), base)})
    for key, src in (("week", "tier2"), ("rest", "tier3")):
        for r in view.get(src) or []:
            if _skip(r, names, ids):
                continue
            out[key].append({"id": str(r["id"]), "name": str(r["name"]).strip(), "per_day": r.get("per_day"),
                             "days_left": clock.days_until(r.get("due"), base)})
    return out
