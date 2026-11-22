"""Notion のページ → アプリの形への読み替え（HTTP も DB も使わない）。notion_sync から分けた（2026-11-08）。

Notion 側の名前・決まり（プロパティ名・ステータス・種類とタグの対応・除外する種類）はここだけに書く。
Notion の文字は「データ」として扱う（命令として解釈しない。表示と照合だけ）。
"""
from datetime import date as date_cls, datetime

# 「やること」のプロパティ名
TASK_PROPS = {"title": "タスク名", "status": "ステータス", "due": "期限", "plan": "作業予定",
              "priority": "優先度", "kind": "種類", "hours": "所要時間（h）", "summary": "要約"}


STATUS_DONE = "完了"
PRIORITY_FOCUS = "高"                     # 優先度「高」→ 重点（🔥）
# 種類 → アプリのタグ。ここに無い種類は「その他」
KIND_TO_TAG = {"面接対策": "就活", "就活(ES・提出)": "就活", "大学": "大学", "生活・手続き": "私用"}
# ルーレットに入れない種類（取り込まない。取り込み済みの行は「Notion で消えた」と同じ扱い＝抽選から外す）
EXCLUDED_TASK_KINDS = ("遊び",)
# 「予定」のプロパティ名
EVENT_PROPS = {"title": "時刻", "name": "名前", "when": "日時", "kind": "種類", "category": "区分",
               "done": "完了", "memo": "メモ"}


# 取り込まない予定：区分「動かせない(Google)」は Google カレンダーの写し（Google から読んでいる）
EXCLUDED_EVENT_CATEGORIES = ("動かせない(Google)",)
# 取り込まない種類：空き（空き時間はアプリが計算する）／筋トレ・AI面接練習（習慣と重なる）
EXCLUDED_EVENT_KINDS = ("空き", "筋トレ", "AI面接練習")
LOCAL_TZ = None              # 日時を直す先（None＝この PC の時刻。テストで差し替える）

# 選んだデータベースが「やること」「予定」の形か（列の名前と種類）。合わなければ保存も取り込みもしない
# （2026-11-09：「予定」を「やること」にも選んでしまい、名前のない項目が 230 件入った事故の再発防止）
REQUIRED_PROPS = {
    "tasks": {TASK_PROPS["title"]: "title", TASK_PROPS["status"]: "status", TASK_PROPS["due"]: "date"},
    "events": {EVENT_PROPS["name"]: "rich_text", EVENT_PROPS["when"]: "date", EVENT_PROPS["title"]: "title"},
}
SLOT_LABELS = {"tasks": "やること", "events": "予定"}
TYPE_LABELS = {"title": "タイトル", "status": "ステータス", "date": "日付", "rich_text": "テキスト"}


def schema_problems(properties, slot: str) -> list[str]:
    """データソースの列（API の properties）に足りない列 → ["期限（日付）", ...]。空なら合っている"""
    props = properties if isinstance(properties, dict) else {}
    out = []
    for name, typ in REQUIRED_PROPS[slot].items():
        p = props.get(name)
        if not isinstance(p, dict) or p.get("type") != typ:
            out.append(f"{name}（{TYPE_LABELS.get(typ, typ)}）")
    return out


def fits(properties) -> str | None:
    """どちらの形に合うか："tasks" / "events" / None（タイトルの列は1つだけなので両方に合うことはない）"""
    for slot in REQUIRED_PROPS:
        if not schema_problems(properties, slot):
            return slot
    return None


def _rich_plain(arr) -> str:
    if not isinstance(arr, list):
        return ""
    return "".join(str(x.get("plain_text") or "") for x in arr if isinstance(x, dict)).strip()


def _prop(page: dict, name: str) -> dict:
    p = (page.get("properties") or {}).get(name)
    return p if isinstance(p, dict) else {}


def _text(page: dict, name: str) -> str:
    p = _prop(page, name)
    return _rich_plain(p.get("title") if p.get("type") == "title" else p.get("rich_text"))


def _option(page: dict, name: str) -> str:
    p = _prop(page, name)
    v = p.get(p.get("type") or "")
    return str(v.get("name") or "") if isinstance(v, dict) else ""


def _number(page: dict, name: str):
    v = _prop(page, name).get("number")
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _checkbox(page: dict, name: str) -> bool:
    return _prop(page, name).get("checkbox") is True


def _parse_when(s) -> tuple[str, str] | None:
    """Notion の日付・日時 → (この PC の日付 "YYYY-MM-DD", 時刻 "HH:MM" か ""（日付だけ）)"""
    s = str(s or "").strip()
    if not s:
        return None
    if len(s) == 10:
        try:
            return date_cls.fromisoformat(s).isoformat(), ""
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(LOCAL_TZ).replace(tzinfo=None)
    return dt.date().isoformat(), dt.strftime("%H:%M")


def _date_range(page: dict, name: str):
    """日付プロパティ → ((開始日, 開始時刻), (終了日, 終了時刻) か None) / 空なら None"""
    v = _prop(page, name).get("date")
    if not isinstance(v, dict):
        return None
    start = _parse_when(v.get("start"))
    if start is None:
        return None
    return start, _parse_when(v.get("end"))


def task_from_page(page: dict) -> dict:
    t = TASK_PROPS
    kind = _option(page, t["kind"])
    status = _option(page, t["status"])
    due_date, due_time = "", ""
    rng = _date_range(page, t["due"])
    if rng is not None:
        (d0, h0), end = rng
        # 期限が期間のときは終わりの日を期限にする
        due_date, due_time = end if end is not None else (d0, h0)
    hours = _number(page, t["hours"])
    summary = _text(page, t["summary"])
    note_lines = [summary] if summary else []
    if hours is not None:
        note_lines.append(f"所要時間 {hours:g}時間")
    return {
        "page_id": str(page.get("id") or ""),
        "title": _text(page, t["title"])[:200],     # 空＝名前なし（取り込まない）
        "status": status,
        "done": status == STATUS_DONE,
        "due_date": due_date,
        "due_time": due_time,
        "focus": _option(page, t["priority"]) == PRIORITY_FOCUS,
        "kind": kind,
        "tag": KIND_TO_TAG.get(kind, "その他"),
        "excluded": kind in EXCLUDED_TASK_KINDS,
        "note": "\n".join(note_lines),
        "edited": str(page.get("last_edited_time") or "")[:40],
        "plan": _date_range(page, t["plan"]),
    }


def event_from_page(page: dict) -> dict | None:
    """「予定」1ページ → 予定の形。取り込まないもの（Google の写し・空き・習慣と重なる種類・日時なし）は None"""
    e = EVENT_PROPS
    if _option(page, e["category"]) in EXCLUDED_EVENT_CATEGORIES:
        return None
    kind = _option(page, e["kind"])
    if kind in EXCLUDED_EVENT_KINDS:
        return None
    rng = _date_range(page, e["when"])
    if rng is None:
        return None
    title = _text(page, e["name"]) or _text(page, e["title"]) or "(無題)"
    return {"page_id": str(page.get("id") or ""), "origin": "event", "title": title[:300], "kind": kind,
            "range": rng, "done": _checkbox(page, e["done"]), "note": _text(page, e["memo"])}


def _range_rows(item: dict) -> list[dict]:
    """期間を表の行に。日時なら開始〜終了の時刻、日付だけなら終日"""
    (d0, h0), end = item["range"]
    if end is None:
        d1, h1 = d0, h0
    else:
        d1, h1 = end
    if d1 < d0:
        d1, h1 = d0, h0
    allday = not h0
    if not allday and not h1:
        h1 = h0
    return [{"page_id": item["page_id"], "origin": item["origin"], "title": item["title"], "kind": item["kind"],
             "date": d0, "end_date": d1, "start": "" if allday else h0, "end": "" if allday else h1,
             "allday": allday, "done": bool(item["done"]), "note": item.get("note") or ""}]
