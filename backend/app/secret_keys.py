"""秘密の設定のキー（ここだけに書く）。

- SECRET_SETTING_KEYS：画面に中身を返さない設定（API キー・パスワード・合言葉）。settings_api が使う
- PRIVATE_SETTING_KEYS：公開リポジトリに入ってはいけない値（上の秘密＋メールアドレス・Apps Script の URL・
  Notion のデータベース ID）。publish.py が DB に保存された実際の値と照らし合わせる

publish.py は本体を起動せずにこのファイルだけを読む（FastAPI などを import しない）ので、ここでは何も import しない。
"""

# Apps Script の PC の合言葉の入れ替えの途中の新しい値（{"value", "at"}。gcal_sync.rotate_token が書く。2026-12-03）
GAS_TOKEN_PENDING_KEY = "gas_token_pending"

SECRET_SETTING_KEYS = ("gas_token", "money_api_key", "mail_app_password", "notion_token", GAS_TOKEN_PENDING_KEY)

PRIVATE_SETTING_KEYS = SECRET_SETTING_KEYS + ("gas_url", "mail_user", "notion_tasks_ds", "notion_events_ds",
                                             "remote_host", "remote_allowed_login")   # Tailscale の PC の名前・アカウント
