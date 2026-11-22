"""外部（Apps Script・Notion・Gemini）へ JSON を送って JSON を受け取る共通の部品（標準ライブラリの urllib）。

- 失敗はすべて HttpError にそろえる（呼ぶ側は1種類だけ受け止めればよい）
  - status：相手が返した HTTP の番号。つながらない・時間切れ・返事が JSON でないときは None
  - body：相手が返した本文の先頭（エラーの説明を出すため。秘密の値は入れない）
- 時間切れ（timeout 秒）は必ず付ける（裏で動くループが止まったままにならないように）
- テストでは各モジュールの呼び出し（gcal_sync._post_gas など）か、この request を差し替える
"""
import json
import urllib.error
import urllib.request
from typing import Any

DEFAULT_TIMEOUT = 30


class HttpError(Exception):
    """外部への要求の失敗（画面・記録に出せる短い説明。トークンなどの秘密は含めない）"""

    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


def request(method: str, url: str, body=None, headers: dict | None = None,
            timeout: float = DEFAULT_TIMEOUT) -> Any:
    """JSON の要求を送り、返事の JSON を返す（返事が空なら None）。失敗は HttpError"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read()
    except urllib.error.HTTPError as e:
        try:
            text = e.read().decode("utf-8", "replace")[:500]
        except OSError:
            text = ""
        raise HttpError(f"HTTP {e.code}", status=e.code, body=text) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HttpError(f"接続できません: {type(e).__name__}") from None
    if not raw.strip():
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HttpError("返事が JSON ではありません", body=raw[:200].decode("utf-8", "replace")) from None


def post(url: str, body, headers: dict | None = None, timeout: float = DEFAULT_TIMEOUT) -> Any:
    return request("POST", url, body, headers, timeout)


def get(url: str, headers: dict | None = None, timeout: float = DEFAULT_TIMEOUT) -> Any:
    return request("GET", url, None, headers, timeout)
