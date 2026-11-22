"""サイト閲覧制限ワーカー（blocker.py と同型：DBを読み取り専用で監視）。

「今日の必須タスク（🔒今日のノルマ）」が全部終わるまで、制限キーワードを
タイトルに含むウィンドウ（YouTube・マンガサイト等を開いたブラウザ）を
検知した瞬間に最小化し続ける。全部終わった時点で、その日は自由に閲覧できる。

- 解放条件は「今日の必須＋今日の習慣がすべて完了」。判定は本体（gate_api）が行い、
  結果 settings["gate_today"] をこのワーカーは読むだけ（読み方は backend/app/policy.py で本体と共通）
- DB が読めないときは前回読めた内容で続け、一度も読めていなければ制限する（安全側）
- 制限キーワードのON/OFF・編集はアプリの編集タブ「🔒 解放条件の設定」から
- 起動: start_all.bat・見守りタスクが自動起動／停止: stop_all.bat（制限中は AI 審査つきの申請が必要）

管理者権限は不要（hostsは触らない）。全ブラウザ・全アプリのウィンドウが対象。
"""
import re
import time
import unicodedata

import appctl
import winapi

policy = appctl.import_policy()   # 本体と同じ解放判定とキーワード（backend/app/policy.py。標準ライブラリだけ）

DB_FILE = appctl.DB_FILE
SETTING_KEYS = ("site_block_enabled", "site_block_off_date", "site_block_list", "emergency_unlock_day", "gate_today")
CHECK_INTERVAL_SEC = 2
# 設定に無くても常に対象にする（時間を溶かす定番。設定の一覧と合わせて判定。一覧は policy.py に1つだけ）
BUILTIN_KEYWORDS = list(policy.SITE_ALWAYS_KEYWORDS)
# 「YouTube」だけは部分一致にしない（2026-11-03 依頼者の指示）：
# NotebookLM などで「YouTube」を含む資料名・ノート名がウィンドウのタイトルに入ると最小化されてしまうため、
# 動画サイト本体のタブ（Chrome のタイトルが "〜 - YouTube" で終わる／"YouTube" で始まる＝トップ・YouTube Music・Studio）だけを対象にする。
# 他のキーワード（Prime Video・Netflix・設定の一覧）は従来どおり部分一致。
_YT_SEG = re.compile(r"^(\(\d+\)\s*)?youtube(\s|$)")   # "youtube" / "(3) youtube" / "youtube music" / "youtube studio"


def _is_youtube_tab(title: str) -> bool:
    # ウィンドウタイトルを " - " で区切った各部分が「YouTube」そのもの（または YouTube Music 等）なら動画サイト本体
    return any(_YT_SEG.match(seg.strip()) for seg in title.split(" - "))


def title_hits(title: str, keywords) -> bool:
    for k in keywords:
        if k == "youtube":
            if _is_youtube_tab(title):
                return True
        elif k in title:
            return True
    return False


def foreground_title() -> str:
    return winapi.foreground_title()


def minimize_foreground():
    winapi.minimize(winapi.foreground_window())


def norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").lower()


def site_keywords(settings: dict) -> list:
    """設定の一覧＋既定のキーワード（正規化済み）。お知らせ（lock_notice.py）も同じものを使う"""
    custom = settings.get("site_block_list") or []
    if not isinstance(custom, list):
        custom = []   # 設定が壊れていても既定のキーワードでは止め続ける
    return [norm(str(k)) for k in list(custom) + BUILTIN_KEYWORDS if str(k).strip()]


def main():
    print("サイト制限ワーカーを起動しました（必須タスク完了で解放）。")
    print(f"監視対象DB: {DB_FILE}")
    settings = {}   # 前回読めた設定（DB が一時的に読めないときに使う。最初は空＝制限する）
    last_error = ""
    while True:
        fresh = appctl.read_settings(SETTING_KEYS)
        if fresh is not None:
            settings = fresh
        try:
            if policy.block_active(settings, "site") and not policy.worker_unlocked(settings, "site"):
                keywords = site_keywords(settings)
                title = norm(foreground_title())
                if title and title_hits(title, keywords):
                    minimize_foreground()  # 見た瞬間に最小化（開けない）
        except Exception as e:
            # 想定外の値でワーカーごと落ちると、見守りタスクが起こすまで制限が外れるため、ループは止めない。
            # 記録は内容が変わったときだけ（2秒ごとに同じ行を増やさない）
            msg = f"{type(e).__name__}: {e}"
            if msg != last_error:
                appctl.log("workers.log", f"サイト制限の確認で想定外のエラー（続けます）: {msg}")
                last_error = msg
        time.sleep(CHECK_INTERVAL_SEC)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nサイト制限ワーカーを停止しました。")
