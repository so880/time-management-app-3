# -*- coding: utf-8 -*-
"""stop_all のゲート：制限中は本人の一存では解除できない（AI 審査）。

- ゲーム制限（目標未達 or 時間帯外）とサイト制限（必須タスク未完了）を確認
- どちらかが「まだ制限中」なら、policy.UNLOCK_MIN_CHARS（60）文字以上の理由と時間帯を本体
  （/api/gate/emergency_unlock）へ送り、AI（Gemini）の審査官が「事実かつ必要」と判断した場合だけ、
  申請した今日の時間帯だけ解除される（ワーカーは止めず、その時間帯は見送る）
- 本体が止まっている／Gemini キーが無いときは申請できない＝解除されない
- DB が読めない・本体の判定が古いときは「制限中」として扱う（判定は backend/app/policy.py で共通）
- 申請と結果は本体の unlock_requests テーブルと logs/emergency_unlock.log の両方に残る
- すべて解放済み／制限オフの日は、そのまますぐ止まる

stop_all.bat から呼ばれる。単独実行も可。
"""
import json
import sys
import time

import appctl

policy = appctl.import_policy()   # ワーカーと同じ解放判定・理由の最低文字数

LOG_NAME = "emergency_unlock.log"
SETTING_KEYS = ("block_enabled", "block_off_date", "site_block_enabled", "site_block_off_date",
                "emergency_unlock_day", "gate_today")


def read_state():
    """(ゲームが制限中か, サイトが制限中か)。DB が読めないときは両方「制限中」（安全側）"""
    s = appctl.read_settings(SETTING_KEYS)
    if s is None:
        return True, True
    game_blocked = policy.block_active(s, "game") and not policy.worker_unlocked(s, "game")
    site_blocked = policy.block_active(s, "site") and not policy.worker_unlocked(s, "site")
    return game_blocked, site_blocked


def request_unlock(reason, gates, start, end):
    """解除申請を本体（AI審査）に送る。戻り値 (approved, message)。
    本体が止まっている・Geminiキーが無い → 申請できない（＝解除されない）"""
    try:
        res = appctl.api_post("/api/gate/emergency_unlock",
                              {"reason": reason, "gates": gates, "start": start, "end": end}, timeout=60) or {}
        return bool(res.get("approved")), str(res.get("judge") or "")
    except appctl.ApiError as e:
        try:
            detail = json.loads(e.detail).get("detail", "")
        except (ValueError, AttributeError):
            detail = str(e)
        return False, f"受け付けられません：{detail}"
    except Exception as e:
        return False, f"本体に接続できません（本体が動いていないと解除申請はできません）: {type(e).__name__}"


def write_log(line_text):
    """申請の結果をファイルにも残す（本体側の記録とは別に、自分で見返す用）"""
    appctl.log(LOG_NAME, line_text)


def ask_time(label):
    """時刻を1つ入力してもらう（"9:00" も可）。"HH:MM" にそろえて返す。q・中断なら None"""
    while True:
        try:
            v = input(f" {label}（HH:MM）> ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if v.lower() == "q":
            return None
        hm = policy.norm_hm(v)
        if hm:
            return hm
        print(" !! 例：14:00 のように入力してください")


def kill_all(everything=False, keep_locks=False):
    """止める対象を選んで停止する（Life_app のプロセスだけ。判定は appctl で launcher と共通）。

    - 既定（everything=False）：ロックだけ＝ blocker.py と site_blocker.py。
      小窓・バックエンド・画面・PCトラッカーはそのまま動き続ける。
    - everything=True（stop_all.bat all）：本体・画面・小窓・記録ワーカーも止める。
      見守りタスクが本体を起こし直さないよう、runtime.json に「本人が止めた」と残す（start_all で消える）
    - keep_locks=True：制限中なので blocker / site_blocker は残す
    """
    log = "launcher.log"
    if everything:
        appctl.write_runtime(stopped_by_user=True, stopped_boot=appctl.boot_time())   # 次に PC を起動するまで有効
        appctl.stop_scripts((appctl.WIDGET, appctl.NOTICE, "pc_tracker.py", "webcam_worker.py"), log)
        appctl.stop_frontend(log)
        appctl.stop_backend(log)
    if not keep_locks:
        appctl.stop_scripts(appctl.LOCK_WORKERS, log)


def main():
    args = [a.lower() for a in sys.argv[1:]]
    if "check_only" in args:
        # uninstall_guard_task.bat 用：制限中なら終了コード1（何も止めない）
        g, s_ = read_state()
        sys.exit(1 if (g or s_) else 0)
    everything = "all" in args
    what = "アプリ全体" if everything else "ゲーム・サイトのロック（小窓や画面は残ります）"
    game_blocked, site_blocked = read_state()
    if not game_blocked and not site_blocked:
        print(f"制限はすべて解放済み（またはオフ）です。{what}を停止します...")
        kill_all(everything)
        print("停止しました（制限は今日はもう解放済みです）。")
        time.sleep(2)
        return

    gates = "+".join(x for x, b in (("game", game_blocked), ("site", site_blocked)) if b)
    print("=" * 60)
    if game_blocked:
        print(" 🎮 ゲーム制限がまだ有効です（ノルマ未完了・勉強目標未達・時間帯外のいずれか）")
    if site_blocked:
        print(" 🔒 サイト制限がまだ有効です（今日の必須タスク・習慣が未完了）")
    print("")
    print(" 制限中は、あなた一人の判断では解除できません。")
    print(f" 解除が本当に必要なら、何時から何時まで・何のために必要かを{policy.UNLOCK_MIN_CHARS}文字以上で書いて申請してください。")
    print(" AI の審査官が審査し、事実かつ必要と判断した場合だけ、その時間帯だけ解除されます。")
    print(" （申請内容と結果はすべて記録され、アプリの「制限」タブで見られます）")
    print(" 申請せずにロック以外だけ止める場合は s、やめる場合は q を入力してください。")
    print("=" * 60)
    while True:
        try:
            reason = input(" 解除理由 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n 中止しました。制限はそのまま動き続けます。")
            time.sleep(2)
            return
        if reason.lower() == "q":
            print(" 中止しました。制限はそのまま動き続けます。")
            time.sleep(2)
            return
        if reason.lower() == "s":
            if everything:
                print(" ロック（ゲーム・サイト制限）以外を停止します...")
                kill_all(True, keep_locks=True)
                print(" 停止しました。制限は動き続けています。")
            else:
                print(" ロック以外に止めるものがありません。")
            time.sleep(2)
            return
        if len(reason) < policy.UNLOCK_MIN_CHARS:
            print(f" !! 短すぎます（{len(reason)}文字）。{policy.UNLOCK_MIN_CHARS}文字以上で、"
                  "何が・いつ・なぜ必要かを書いてください。")
            continue
        break
    start = ask_time("解除の開始時刻")
    end = ask_time("解除の終了時刻") if start else None
    if not start or not end:
        print(" 中止しました。制限はそのまま動き続けます。")
        time.sleep(2)
        return
    print(" 審査中です…（最大1分）")
    approved, msg = request_unlock(reason, gates, start, end)
    write_log(f"gates={gates} {start}-{end} approved={approved} judge={msg} reason={reason}")
    if not approved:
        print(f" ✖ 却下されました：{msg}")
        print(" 制限はそのまま動き続けます。")
        time.sleep(4)
        return
    print(f" ✔ 承認されました：{msg}")
    print(f" {start}〜{end} の間だけ解除されます（ワーカーは動いたまま、その時間帯は見送ります）。")
    if everything:
        kill_all(True, keep_locks=True)
        print(" ロック以外を停止しました（ロックは動いたまま、承認された時間帯だけ見送ります）。")
    else:
        print(" ロックは止めていません（承認された時間帯だけ見送ります）。")
    time.sleep(2)


if __name__ == "__main__":
    main()
