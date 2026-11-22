"""Notion の公式 REST API（https://developers.notion.com/reference）を呼ぶ部分。notion_sync から分けた（2026-11-08）。

トークンは settings の notion_token にだけ保存する（画面には返さない）。テストでは _request を差し替える。
"""
import json
import re

from . import http_json
from .notion_mapping import _rich_plain

API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2026-03-11"     # Notion-Version ヘッダー（2026-11 時点の最新。data_sources の API）
HTTP_TIMEOUT = 30
# settings のキー
TOKEN_KEY = "notion_token"               # 秘密（画面には返さない）
QUERY_PAGE_SIZE = 100
QUERY_MAX_PAGES = 50         # 100件×50＝5,000件まで。超えたら取り込みを失敗として扱う
_PAGE_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")


class NotionError(Exception):
    """Notion の API の失敗（画面に出す短い説明。トークンは含めない）"""


HTTP_HINTS = {401: "トークンが正しくありません", 403: "権限がありません（インテグレーションの機能の設定を確認）",
              404: "見つかりません（ページをインテグレーションに共有しているか確認）",
              429: "回数の制限にかかりました（次の取り込みで再試行します）"}


def _request(method: str, path: str, token: str, body: dict | None = None) -> dict:
    try:
        r = http_json.request(method, API_BASE + path, body, timeout=HTTP_TIMEOUT, headers={
            "Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION})
    except http_json.HttpError as e:
        if e.status is None:
            raise NotionError(f"Notion に接続できません: {e}") from None
        msg = ""
        try:
            msg = str(json.loads(e.body).get("message") or "")
        except (ValueError, AttributeError):
            msg = ""
        raise NotionError(f"Notion {e.status}: {HTTP_HINTS.get(e.status) or msg[:120]}") from None
    return r if isinstance(r, dict) else {}


def _norm_id(page_id: str) -> str:
    """ページ・データソースの ID を確かめる（URL のパスに入れるので、形の違うものは使わない）"""
    s = str(page_id or "").strip()
    if not _PAGE_ID_RE.match(s):
        raise NotionError("ID の形が正しくありません")
    return s


def retrieve_data_source(token: str, ds_id: str) -> dict:
    """データソース1つ（列の定義 properties と名前 title）。GET /v1/data_sources/{id}"""
    ds_id = _norm_id(ds_id)
    r = _request("GET", f"/data_sources/{ds_id}", token)
    props = r.get("properties")
    return {"id": ds_id, "title": _rich_plain(r.get("title")) or "(名前なし)",
            "properties": props if isinstance(props, dict) else {}}


def list_data_sources(token: str) -> list[dict]:
    """インテグレーションに共有されているデータベース（データソース）の一覧 [{id, title, database_id, properties}]
    （properties は検索の結果に含まれていればその値。無ければ {}＝呼び出し側で retrieve_data_source を使う）"""
    out, cursor = [], None
    for _ in range(20):
        body = {"filter": {"property": "object", "value": "data_source"}, "page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        r = _request("POST", "/search", token, body)
        for d in r.get("results") or []:
            if d.get("object") != "data_source":
                continue
            parent = d.get("parent") or {}
            props = d.get("properties")
            out.append({"id": str(d.get("id") or ""), "title": _rich_plain(d.get("title")) or "(名前なし)",
                        "database_id": str(parent.get("database_id") or ""),
                        "properties": props if isinstance(props, dict) else {}})
        if not r.get("has_more"):
            break
        cursor = r.get("next_cursor")
    return out


def query_all(token: str, ds_id: str) -> list[dict]:
    """データソースの全ページ（ごみ箱のものは除く）。上限を超えて途中までしか読めなかったら NotionError
    （途中までの結果で「Notion で消えた」と判断して抽選から外さないように）"""
    ds_id = _norm_id(ds_id)
    out, cursor = [], None
    for _ in range(QUERY_MAX_PAGES):
        body: dict = {"page_size": QUERY_PAGE_SIZE}
        if cursor:
            body["start_cursor"] = cursor
        r = _request("POST", f"/data_sources/{ds_id}/query", token, body)
        out.extend(p for p in (r.get("results") or []) if p.get("object") == "page" and not p.get("in_trash"))
        if not r.get("has_more"):
            return out
        cursor = r.get("next_cursor")
    raise NotionError(f"ページが多すぎます（{QUERY_PAGE_SIZE * QUERY_MAX_PAGES}件まで。前のデータのままにします）")
