"""🔒 制限のルール（定数と判定）を1か所にまとめたもの。

本体（gate_api / exemption_api / presence_api / logic）と、ワーカー（blocker.py / site_blocker.py /
stop_guard.py）の両方がここを読む。ワーカーは本体を import しない（FastAPI や DB の準備が要らないように、
このファイルは標準ライブラリだけで書く）。

依頼者の決定（docs/BACKLOG.md）：
- ゲームができる時間帯は 07:00〜21:00 に固定（設定では変えられない）
- 面接などの特例は前後60分、開始の24時間以上前に登録されたものだけ
- 制限を弱める変更（解除の抜け道・設定ロックの緩和）は行わない

時刻 "HH:MM" の扱いはここの関数だけで行う（norm_hm・parse_hm・hm_minutes・span_minutes・minutes_to_hm・
shift_clamped・in_window）。in_window は文字列の比較なので、入口で norm_hm に通して "HH:MM" にそろえてから使う。
"""
import time
from datetime import datetime, timedelta

# ---- ゲームができる時間帯（起きている時間。21:00〜翌7:00 は不可）----
GAME_WINDOW = {"start": "07:00", "end": "21:00"}
# 在席の監視時間帯（ゲームの時間帯と同じ）
MONITOR_WINDOW = dict(GAME_WINDOW)

# ---- 面接などの特例（Google カレンダーの予定・AI 審査の申請 共通）----
EXEMPT_KINDS = ("面接", "面談", "説明会", "選考", "座談会", "インターン", "テスト", "試験",
                "GD", "グループディスカッション")
EXEMPT_MARGIN_MIN = 60      # 前後の余白（準備・移動）。2026-11-03：15→60（依頼者の指示）
EXEMPT_MIN_LEAD_HOURS = 24  # 開始の24時間以上前に登録されたものだけ
EXEMPT_MAX_MINUTES = 180    # 1件の長さの上限（前後の余白は別）。Google カレンダーの予定・AI 審査の申請 共通
EXEMPT_WEEK_CAP = 3         # AI 審査の申請の承認は週3件まで（Google カレンダーの予定には付けない：依頼者の指示）
# Google カレンダーの予定による特例は、1日の合計（前後の余白を除く）をこの分数までにする（2026-11-06 依頼者の承認）
EXEMPT_CALENDAR_DAY_MAX_MINUTES = 240

# ---- 緊急解除（stop_all の AI 審査）の上限（2026-11-06 依頼者の承認）----
UNLOCK_DAILY_MAX = 2             # 1日に申請できる回数（承認・却下・審査できなかった分を含む）
UNLOCK_RETRY_WAIT_MIN = 30       # 却下されたあと、次の申請までに空ける分数
UNLOCK_MAX_MINUTES = 180         # 1回の解除の長さの上限（分）
UNLOCK_MIN_CHARS = 60            # 解除理由の最低文字数（本体の審査の受付と stop_guard の入力欄で共通）
# 小窓の再起動（restart_all など）による計測の途切れを「同じ計測の続き」とみなす長さ（秒）。
# 小窓（widget/state.py の RESUME_LIMIT_SEC）と本体（widget_sessions.CHAIN_GAP_SEC：記録を受け付ける長さの確認）で
# 同じ値を使う（ここだけに書く）
WIDGET_RESUME_LIMIT_SEC = 10 * 60

# ---- サイト制限のキーワード（ウィンドウのタイトルに含まれていたら最小化。大文字・小文字は区別しない）----
# 常に対象にするもの（設定の一覧から消しても対象のまま。site_blocker が設定の一覧と合わせて使う）
SITE_ALWAYS_KEYWORDS = ("YouTube", "Prime Video", "プライム・ビデオ", "プライムビデオ", "Netflix", "Twitch",
                        "TikTok", "ニコニコ", "Abema", "Steam", "Shadowverse", "シャドウバース", "DMM GAMES")
# 設定 site_block_list の初期値（新しい DB のとき。画面で増やせる。制限中は減らせない）
SITE_DEFAULT_KEYWORDS = ("YouTube", "ニコニコ", "Netflix", "Abema", "TVer",
                         "Twitter", "pixiv", "マンガ", "コミック", "comic",
                         "Prime Video", "プライム・ビデオ", "プライムビデオ")

# ---- ゲーム制限の自動検知（設定 block_process_list に書かなくても止める。blocker.py が使う）----
# 1) ゲームのランチャー・ストア本体（これが動いているとゲームも起動できる）
GAME_LAUNCHERS = frozenset({
    "steam.exe", "steamwebhelper.exe", "steamservice.exe",
    "epicgameslauncher.exe", "epicwebhelper.exe",
    "battle.net.exe", "battle.net launcher.exe",
    "riotclientservices.exe", "riotclientux.exe", "leagueclient.exe", "valorant.exe", "valorant-win64-shipping.exe",
    "origin.exe", "eadesktop.exe", "ealauncher.exe", "upc.exe", "ubisoftconnect.exe", "ubisoftgamelauncher.exe",
    "galaxyclient.exe", "goggalaxy.exe", "rockstarlauncher.exe",
    "genshinimpact.exe", "starrail.exe", "zenlesszonezero.exe", "hoyoplay.exe",
    "shadowversewb.exe", "shadowverse.exe",
})
# 2) 実行ファイルの場所でゲームと判定する（Steam でインストールしたものは全部ここに入る）
GAME_PATH_PARTS = ("\\steamapps\\common\\", "\\epic games\\", "\\riot games\\",
                   "\\battle.net\\", "\\ubisoft game launcher\\games\\", "\\gog galaxy\\games\\",
                   "\\hoyoplay\\", "\\genshin impact\\", "\\cygames\\")
# 3) 実行ファイルと同じフォルダに Steam / Unity / Unreal の部品があればゲーム
GAME_SIBLING_FILES = ("steam_api.dll", "steam_api64.dll", "steamclient.dll", "steamclient64.dll",
                      "unityplayer.dll", "gameassembly.dll")
GAME_SUFFIX_HINTS = ("-win64-shipping.exe", "-win32-shipping.exe", "-wingdk-shipping.exe")  # Unreal Engine 製
# 4) 作業に必要なので名前では止めない（ただしゲームの場所にある exe は名前を変えても止める）
NEVER_BLOCK = frozenset({"discord.exe", "code.exe", "chrome.exe", "msedge.exe", "firefox.exe", "explorer.exe",
                         "python.exe", "pythonw.exe", "node.exe", "cmd.exe", "powershell.exe", "windowsterminal.exe",
                         "slack.exe", "zoom.exe", "teams.exe", "ms-teams.exe", "obs64.exe", "spotify.exe"})

# ---- 📷 在席の確かめ（2026-11-10 依頼者の決定）----
# 習慣の完了・ゲームの勉強目標に数える分＝本体が確かめたタイマーの区間 ∩ カメラで「席にいた」と判定した分。
# 1分ごとに判定する（P＝席にいた・A＝いなかった・D＝暗すぎる・N＝カメラが使えない／サンプル不足）。
# D・N の分は数えない（安全側）。ワーカー（webcam_worker.py）と本体（services/presence.py）の両方がここを読む
PRESENCE_SAMPLE_SEC = 2              # ワーカーが1枚撮って判定する間隔（秒）
PRESENCE_RATIO = 0.5                 # その分のサンプルのうち、この割合以上で顔があれば P（依頼者のルール）
PRESENCE_ALLOWED_ABSENCE_MIN = 2     # タイマーの区間の中の、前後を P に挟まれたこの分数以下の A は数える（トイレ・資料を取る等）
PRESENCE_MIN_SAMPLES_PER_MIN = 15    # 1分のサンプルがこれ未満なら N（カメラが使えない）＝数えない
PRESENCE_SCORE_THRESHOLD = 0.6       # 顔検出（YuNet）の確からしさの基準（較正で変えられる。下げる＝甘くするのは翌日から）
PRESENCE_SCORE_RANGE = (0.3, 0.95)   # 基準として設定できる範囲
PRESENCE_DARK_BRIGHTNESS = 10        # 平均輝度（0〜255）がこれ未満のサンプルは「暗すぎる」（カバー・真っ暗な部屋）
PRESENCE_DARK_RANGE = (5, 60)        # 暗さの基準として設定できる範囲（下げる＝甘くするのは翌日から）
# 写真の疑い（生きているか）：5分ごとの区切りで、顔の中心がほとんど動かず（標準偏差が下の px 未満。判定用に
# 幅 PRESENCE_DETECT_WIDTH に縮めた画像の上の px）、その間キーボード・マウスの操作も無ければ、その5分は席にいたと数えない。
# 正直な限界：スマホで動画を映すと見分けられない（docs/SECURITY.md）
PRESENCE_DETECT_WIDTH = 320
LIVENESS_WINDOW_MIN = 5
LIVENESS_CENTER_STD_PX = 1.5
LIVENESS_MIN_FACES = 20              # 区切りの中で顔の位置がこの数未満なら判定しない（判定材料が足りない）


def presence_minute_state(samples: int, detected: int, dark: int) -> str:
    """1分のサンプルの数・顔があった数・暗かった数 → "P" / "A" / "D" / "N"（依頼者のルール）"""
    samples, detected, dark = int(samples or 0), int(detected or 0), int(dark or 0)
    if samples < PRESENCE_MIN_SAMPLES_PER_MIN:
        return "N"
    if dark * 2 >= samples:
        return "D"
    return "P" if detected >= samples * PRESENCE_RATIO else "A"


def presence_credited_flags(states: list[str], live: list[bool] | None = None) -> list[bool]:
    """タイマーの区間の中の各分（古い順）を数えるか。
    - P（写真の疑いが無いもの）は数える
    - A が PRESENCE_ALLOWED_ABSENCE_MIN 分以下だけ続き、その前後がどちらも区間の中の数える分なら、その A も数える
    - D・N・写真の疑い（live=False の P）は数えない（A の前後の「数える分」にもならない）"""
    live = live or [True] * len(states)
    ok = [s == "P" and bool(lv) for s, lv in zip(states, live)]
    out = list(ok)
    i = 0
    n = len(states)
    while i < n:
        if states[i] == "A":
            j = i
            while j < n and states[j] == "A":
                j += 1
            if j - i <= PRESENCE_ALLOWED_ABSENCE_MIN and i > 0 and j < n and ok[i - 1] and ok[j]:
                for k in range(i, j):
                    out[k] = True
            i = j
        else:
            i += 1
    return out


def liveness_suspicious(centers: list[tuple[float, float]], no_input: bool) -> bool:
    """5分の区切りの顔の中心 [(x, y)] と「その間に操作が無かったか」→ 写真の疑いか"""
    if not no_input or len(centers) < LIVENESS_MIN_FACES:
        return False
    n = len(centers)
    mx = sum(c[0] for c in centers) / n
    my = sum(c[1] for c in centers) / n
    sx = (sum((c[0] - mx) ** 2 for c in centers) / n) ** 0.5
    sy = (sum((c[1] - my) ** 2 for c in centers) / n) ** 0.5
    return max(sx, sy) < LIVENESS_CENTER_STD_PX


# ---- 📷 勉強ではない状態の判定（2026-11-11 依頼者の承認）----
# 小窓のタイマーが動いている間だけ、カメラの数値（webcam_worker → activity_vision.py）から
# 「明らかにスマホを触っている」「大きくリクライニングしている」を判定する。誤検知を出さないことが最優先で、
# 迷う（数値が足りない・基準が無い・しきい値が決まっていない）ときは勉強として数える。
# 段階（settings activity_stage）：eval＝評価（ラベルと数値を記録するだけ）／record＝記録だけ（判定を記録し、
# 小窓で「合っていましたか」を聞くだけ）／on＝本番（タイマーを止め、その分を数えない）。本体（services/activity.py）が読む
ACTIVITY_STAGES = ("eval", "record", "on")
ACTIVITY_LABELS = ("screen", "notes", "think", "phone", "recline")   # 評価のラベル（画面の名前は services/activity）
ACTIVITY_STUDY_LABELS = ("screen", "notes", "think")                # 勉強として数えるべきもの（誤検知を数える側）
ACTIVITY_SAMPLE_SEC = 2                 # 数値を取る間隔（秒）
ACTIVITY_MIN_SAMPLES_PER_MIN = 15       # 1分のサンプルがこれ未満の分は判定しない（迷う＝勉強）
ACTIVITY_PHONE_MINUTE_RATIO = 0.7       # スマホ：1分のうちこの割合以上のサンプルで4つの条件がそろった分
ACTIVITY_RECLINE_MINUTE_RATIO = 0.8     # リクライニング：1分のうちこの割合以上のサンプルで姿勢が当てはまった分が
ACTIVITY_RECLINE_RUN_MIN = 3            # この分数以上続いたとき（続いた分すべてを「勉強ではない」とする）
ACTIVITY_PHONE_MIN_IDLE_SEC = 8         # キーボード・マウスの操作がこの秒数以上無いこと（スマホの条件4）
ACTIVITY_HAND_MARGIN = 0.1              # スマホの枠を幅・高さのこの割合だけ広げた範囲に手の点があること（条件2）
ACTIVITY_PHONE_GATE_SCORE = 0.4         # ワーカーが手の検出を動かすスマホらしさ（これ未満なら手は調べない：重いので）
ACTIVITY_PITCH_GATE = 0.05              # ワーカーが物の検出を動かす「基準より下を向いている」量（頭の角度の差）
ACTIVITY_BASELINE_MIN_SAMPLES = 60      # 基準（本人のいつもの姿勢）を作るのに要る「画面で勉強」のサンプル（約2分）
# しきい値（評価で案を出し、本人が当てはめる）。None＝その条件は使わない（スマホの2つは必須）
ACTIVITY_THRESHOLDS_DEFAULT = {"phone_score": 0.6, "pitch_down": 0.15,
                               "face_ratio": None, "shoulder_ratio": None, "pitch_up": None, "drop_delta": None}
# 設定できる範囲と、「甘くする（判定が出にくくなる）」向き（+1＝大きくすると甘い、-1＝小さくすると甘い）
ACTIVITY_THRESHOLD_RANGES = {"phone_score": (0.5, 0.95), "pitch_down": (0.05, 1.0), "face_ratio": (0.5, 0.95),
                             "shoulder_ratio": (0.5, 0.95), "pitch_up": (0.02, 1.0), "drop_delta": (0.02, 1.0)}
ACTIVITY_LOOSER_DIRECTION = {"phone_score": 1, "pitch_down": 1, "face_ratio": -1, "shoulder_ratio": -1,
                             "pitch_up": 1, "drop_delta": 1}
ACTIVITY_REQUIRED = {"phone": ("phone_score", "pitch_down"), "recline": ("face_ratio", "shoulder_ratio")}
ACTIVITY_OVERLAY_CLOSE_SEC = 10         # 本番の大きな表示を閉じられるようになるまでの秒数
ACTIVITY_ASK_TTL_SEC = 10 * 60          # 記録だけの段階で「合っていましたか」を出しておく長さ
ACTIVITY_KEEP_DAYS = 14                 # 数値の記録（評価のラベルの無いもの）を残す日数
ACTIVITY_KEEP_LABELED_DAYS = 180        # 評価のラベルの付いた数値を残す日数（しきい値の見直しに使う）


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def activity_phone_sample(f: dict, th: dict, base: dict | None) -> bool:
    """1つのサンプルが「スマホ」の4つの条件をすべて満たすか（どれか分からなければ False＝勉強の側）：
    1. cell phone の確からしさ ≥ phone_score  2. その枠が手の点と重なる  3. 頭が基準より pitch_down 以上下を向く
    4. キーボード・マウスの操作が ACTIVITY_PHONE_MIN_IDLE_SEC 秒以上無い"""
    if not base:
        return False
    score, pitch, idle = _num(f.get("phone_score")), _num(f.get("head_pitch")), _num(f.get("idle_sec"))
    t_score, t_pitch, b_pitch = _num(th.get("phone_score")), _num(th.get("pitch_down")), _num(base.get("head_pitch"))
    if None in (score, pitch, idle, t_score, t_pitch, b_pitch):
        return False
    return (score >= t_score and f.get("phone_hand") is True and pitch - b_pitch >= t_pitch
            and idle >= ACTIVITY_PHONE_MIN_IDLE_SEC)


def activity_recline_sample(f: dict, th: dict, base: dict | None) -> bool:
    """1つのサンプルが「深くもたれた姿勢」か。本人の基準からの差で見る（どれか分からなければ False）：
    顔の大きさ ≤ 基準×face_ratio かつ 肩幅 ≤ 基準×shoulder_ratio（後ろに下がって小さく映る）、
    使う設定なら 頭が基準より pitch_up 以上上を向く・顔と肩の縦の差が基準から drop_delta 以上変わる"""
    if not base:
        return False
    fw, sw = _num(f.get("face_w")), _num(f.get("shoulder_w"))
    bfw, bsw = _num(base.get("face_w")), _num(base.get("shoulder_w"))
    t_face, t_sh = _num(th.get("face_ratio")), _num(th.get("shoulder_ratio"))
    if None in (fw, sw, bfw, bsw, t_face, t_sh) or bfw <= 0 or bsw <= 0:
        return False
    if not (fw <= bfw * t_face and sw <= bsw * t_sh):
        return False
    t_up = _num(th.get("pitch_up"))
    if t_up is not None:
        pitch, b_pitch = _num(f.get("head_pitch")), _num(base.get("head_pitch"))
        if pitch is None or b_pitch is None or b_pitch - pitch < t_up:
            return False
    t_drop = _num(th.get("drop_delta"))
    if t_drop is not None:
        drop, b_drop = _num(f.get("head_drop")), _num(base.get("head_drop"))
        if drop is None or b_drop is None or abs(drop - b_drop) < t_drop:
            return False
    return True


def activity_verdicts(minutes: list[tuple[int, int, int, int]]) -> list[str]:
    """分ごとの (分の番号, サンプル数, スマホの条件がそろった数, 姿勢が当てはまった数)（古い順。番号は
    UNIX 秒 // 60 など、続いた分が 1 ずつ増える数）→ 各分の判定 "phone" / "recline" / ""（勉強として数える）。
    - サンプルが ACTIVITY_MIN_SAMPLES_PER_MIN 未満の分は判定しない（"" で、リクライニングの続きも切れる）
    - スマホ：その分のサンプルの ACTIVITY_PHONE_MINUTE_RATIO 以上
    - リクライニング：ACTIVITY_RECLINE_MINUTE_RATIO 以上の分が ACTIVITY_RECLINE_RUN_MIN 分以上続いたとき、続いた分すべて"""
    out = [""] * len(minutes)
    lean = [False] * len(minutes)
    for i, (_m, n, phone, rec) in enumerate(minutes):
        if n < ACTIVITY_MIN_SAMPLES_PER_MIN:
            continue
        if phone >= n * ACTIVITY_PHONE_MINUTE_RATIO:
            out[i] = "phone"
        elif rec >= n * ACTIVITY_RECLINE_MINUTE_RATIO:
            lean[i] = True
    i = 0
    while i < len(minutes):
        if not lean[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(minutes) and lean[j + 1] and minutes[j + 1][0] == minutes[j][0] + 1:
            j += 1
        if j - i + 1 >= ACTIVITY_RECLINE_RUN_MIN:
            for k in range(i, j + 1):
                out[k] = "recline"
        i = j + 1
    return out


ACTIVITY_OPTIONAL = ("pitch_up", "drop_delta")   # None＝その条件を使わない（条件が減る＝判定が出やすい側）


def activity_threshold_looser(old: dict, new: dict) -> bool:
    """しきい値の変更が「甘くする（判定が出にくくなる）」ものを含むか。
    必須の条件（スマホの2つ・リクライニングの2つ）を None にするのは、その判定をしなくなるので甘い。
    使わなくてもよい条件（ACTIVITY_OPTIONAL）は、None から数値にする（条件を足す）のが甘い"""
    for key, direction in ACTIVITY_LOOSER_DIRECTION.items():
        a, b = _num(old.get(key)), _num(new.get(key))
        if a is None and b is None:
            continue
        if a is None or b is None:
            optional = key in ACTIVITY_OPTIONAL
            if (b is None and not optional) or (a is None and optional):
                return True
            continue
        if (b - a) * direction > 1e-9:
            return True
    return False


# ---- ⏱ 自動のタイマー（2026-11-19 依頼者の決定）----
# カメラ（在席・勉強ではない状態）と PC の様子（ゲーム・動画サイト）から、勉強のタイマーを自動で始める・止める。
# 判断は本体（services/autotimer.py）、PC の様子は pc_tracker.py が送る。自動の計測は答えるまで保留（何にも数えない）
AUTOTIMER_START_MIN = 2            # 始める条件がそろった分がこの分数続いたら始める（開始はその最初の分の始めにさかのぼる）
AUTOTIMER_AWAY_STOP_MIN = PRESENCE_ALLOWED_ABSENCE_MIN + 1   # 席にいない分（A・D・N・X・写真の疑い）がこの分数続いたら止める
AUTOTIMER_PHONE_STOP_MIN = 2       # スマホの判定の分がこの分数続いたら止める（深くもたれた姿勢は判定そのものが3分以上続いたとき）
AUTOTIMER_DECIDE_DELAY_SEC = 20    # 分が終わってからこの秒数たったら、その分の判定を使う（サンプルは10秒ごとにまとめて届く）
AUTOTIMER_PC_REPORT_SEC = 10       # pc_tracker が PC の様子（ゲーム・動画サイト）を送る間隔
AUTOTIMER_PC_STALE_SEC = 60        # PC の様子がこれ以上届かなければ「分からない」＝自動では始めない・自動の計測は止める
# PC の様子を本体のメモリに残す長さ。自動の計測の始めまでさかのぼって「ゲーム・動画サイトが無かった」ことを確かめるので、
# 自動の計測の最長（記録の上限 sessions.MAX_LOG_MINUTES＝8時間）に余裕10分を足す（10秒ごとで約2,900件・1MB 未満）。
# 40分だった間は、40分を超えた自動の計測が「分からない」として 0分で捨てられていた（2026-11-22）
AUTOTIMER_PC_KEEP_SEC = (8 * 60 + 10) * 60
AUTOTIMER_START_CONFIRM_SEC = 90   # 始める指示を出してから、小窓が「自動で計測中」と知らせるまで待つ長さ（来なければ取りやめ）
AUTOTIMER_MIN_PENDING_MIN = 5      # これより短い自動の計測は、確認を出さずに捨てる（数えない）
AUTOTIMER_COOLDOWN_MIN = 20        # 自動の計測を本人が手で止めたあと、自動では始めない長さ
AUTOTIMER_TICK_SEC = 5             # 本体が始める・止めるを判断する間隔
AUTOTIMER_KEEP_DAYS = 2            # 答えた・期限が切れた保留の記録を残す日数（表示用）
# 裏で常駐するだけのランチャー。前面に無ければ「ゲームを開いている」とはしない（ゲーム本体・前面のランチャーは開いているとする）
AUTOTIMER_BACKGROUND_LAUNCHERS = frozenset({
    "steam.exe", "steamwebhelper.exe", "steamservice.exe", "epicgameslauncher.exe", "epicwebhelper.exe",
    "battle.net.exe", "battle.net launcher.exe", "riotclientservices.exe", "origin.exe", "eadesktop.exe",
    "ealauncher.exe", "upc.exe", "ubisoftconnect.exe", "ubisoftgamelauncher.exe", "galaxyclient.exe", "goggalaxy.exe",
    "rockstarlauncher.exe", "hoyoplay.exe",
})


def autotimer_game_open(names, foreground: str = "") -> bool:
    """ゲームを開いているか。names＝ゲームと判定したプロセス（blocker.is_target に当たるもの）の名前、
    foreground＝前面のウィンドウのプロセスの名前。裏で常駐するランチャーだけなら開いていない。前面にあれば、ランチャーでも開いている"""
    low = {str(n).lower() for n in names}
    if foreground and foreground.lower() in low:
        return True
    return any(n not in AUTOTIMER_BACKGROUND_LAUNCHERS for n in low)


# ---- 時計の確認（2026-11-06）----
# 判定はすべて PC の時計（日本時間）で行う。タイムゾーンを変えると時間帯の判定をずらせるため、
# 日本時間（UTC+9）でないときは「解放しない」（安全側）
EXPECTED_UTC_OFFSET_SEC = 9 * 3600


def clock_ok() -> bool:
    """PC のタイムゾーンが日本時間（UTC+9）か"""
    return time.localtime().tm_gmtoff == EXPECTED_UTC_OFFSET_SEC


# ---- 本体の判定（settings["gate_today"]）の鮮度 ----
# 本体は60秒ごとに gate_today を書き直す。これより古い判定は「本体が止まっている」とみなして使わない
# （解放されたまま本体が落ちると、その日はずっと解放のままになる抜け道を防ぐ。2026-11-06）
GATE_STALE_SEC = 180


def is_exempt_kind(title) -> bool:
    """予定の名前が面接などの特例の種類（EXEMPT_KINDS）か。大文字・小文字を区別しない部分一致"""
    t = str(title or "").lower()
    return any(k.lower() in t for k in EXEMPT_KINDS)


def norm_hm(v) -> str | None:
    """"H:M" / "HH:MM" を "HH:MM" に。不正なら None"""
    try:
        h, m = [int(x) for x in str(v).strip().split(":")[:2]]
    except (ValueError, AttributeError):
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return f"{h:02d}:{m:02d}"


def hm_minutes(hm: str) -> int:
    """"HH:MM" → 0時からの分（正しい形と分かっている値に使う。不明な値は parse_hm）"""
    h, m = [int(x) for x in hm.split(":")[:2]]
    return h * 60 + m


def parse_hm(v) -> int | None:
    """"H:M" / "HH:MM" → 0時からの分。不正・空なら None"""
    hm = norm_hm(v)
    return None if hm is None else hm_minutes(hm)


def minutes_to_hm(minutes: int) -> str:
    """0時からの分 → "HH:MM"（24時間を超えた分は翌日の時刻として回す）"""
    m = int(minutes) % (24 * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def span_minutes(start, end) -> int | None:
    """start〜end の長さ（分）。不正なら None。
    - end が start より前なら日をまたぐ（23:00〜01:00 は 120 分）
    - start と end が同じなら 24時間（1440 分）。0 分とは読まない：
      習慣の「規定時間」が 0 分になると計測なしで完了してしまうため、長い側（＝制限が強い側）に倒す"""
    s, e = parse_hm(start), parse_hm(end)
    if s is None or e is None:
        return None
    return (e - s) % (24 * 60) or 24 * 60


def lead_ok(created, start: datetime) -> bool:
    """作成日時 created（"YYYY-MM-DD HH:MM:SS" / "YYYY-MM-DDTHH:MM:SS" / 秒なし）が、
    開始 start の EXEMPT_MIN_LEAD_HOURS 時間以上前か（面接などの特例の「24時間前に登録」のルール）。
    読めない・無いときは False（特例にしない）。秒の無い値はその分の終わり（:59）とみなす（甘くしない）"""
    s = str(created or "").strip().replace("T", " ")
    try:
        if len(s) >= 19:
            c = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        else:
            c = datetime.strptime(s[:16], "%Y-%m-%d %H:%M") + timedelta(seconds=59)
    except ValueError:
        return False
    return (start - c).total_seconds() >= EXEMPT_MIN_LEAD_HOURS * 3600


def in_window(hm: str, start: str, end: str) -> bool:
    """"HH:MM" が start〜end に入るか。end の時刻になったら外。start > end なら日またぎ。幅ゼロは常に外"""
    if start == end:
        return False
    if start < end:
        return start <= hm < end
    return hm >= start or hm < end


def shift_clamped(day: str, hm: str, minutes: int) -> str:
    """day の hm を minutes ずらす。その日の 00:00〜23:59 からはみ出したら端で止める
    （日をまたいで「夜通しの時間帯」と読まれないように）"""
    t = datetime.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M") + timedelta(minutes=minutes)
    lo = datetime.strptime(f"{day} 00:00", "%Y-%m-%d %H:%M")
    hi = datetime.strptime(f"{day} 23:59", "%Y-%m-%d %H:%M")
    return min(max(t, lo), hi).strftime("%H:%M")


ALL_GATES = "game+site"   # 解除の対象の既定値（ゲームとサイトの両方）。gates はこの形の文字列で持つ


def unlock_window_active(eu: dict | None, gate: str, now: datetime | None = None) -> bool:
    """承認された解除（settings["emergency_unlock_day"]）が「今日・その時間帯・その対象」で有効か。
    gate は "game" か "site" """
    now = now or datetime.now()
    return eu_applies(eu, gate, now.date().isoformat(), now.strftime("%H:%M"))


def eu_applies(eu: dict | None, gate: str, day: str, hm: str) -> bool:
    """承認された解除 eu が、day の hm の時点でその制限（gate）に効いているか"""
    eu = eu or {}
    if eu.get("date") != day or gate not in (eu.get("gates") or ALL_GATES):
        return False
    start, end = norm_hm(eu.get("start") or "00:00"), norm_hm(eu.get("end") or "23:59")
    if start is None or end is None:
        return False   # 読めない時刻は「効かない」に倒す
    return in_window(hm, start, end)


# ---- 制限のオン／オフ（2026-11-06 依頼者の承認：オフにしてもその日だけ。翌日は自動でオンに戻る）----
SWITCH_KEYS = {"game": "block_enabled", "site": "site_block_enabled"}
OFF_DATE_KEYS = {"game": "block_off_date", "site": "site_block_off_date"}   # オフにした日（本体だけが書く）


def block_active(settings: dict, gate: str, now: datetime | None = None) -> bool:
    """その制限が有効か。オフは「オフにした日」の間だけ（日付が変われば、本体が止まっていても有効に戻る）"""
    if settings.get(SWITCH_KEYS[gate], True) is not False:
        return True
    today = (now or datetime.now()).date().isoformat()
    return settings.get(OFF_DATE_KEYS[gate]) != today


def gate_fresh(gt: dict | None, now: datetime | None = None) -> bool:
    """本体の判定 gate_today が今日の分で、GATE_STALE_SEC 以内に書かれたものか"""
    now = now or datetime.now()
    gt = gt or {}
    if gt.get("date") != now.date().isoformat():
        return False
    try:
        updated = datetime.strptime(str(gt.get("updated"))[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    age = (now - updated).total_seconds()
    return -60 <= age <= GATE_STALE_SEC   # 時計のずれ（少し未来）も許す


def worker_unlocked(settings: dict, gate: str, now: datetime | None = None) -> bool:
    """ワーカー（blocker / site_blocker / stop_guard）が使う解放判定。gate は "game" か "site"。
    - 承認された解除の時間帯なら解放（時間帯の境目をワーカー側で正確に守るため、ここでも見る）
    - それ以外は本体の判定 gate_today に従う。古い・無い・読めないときは制限する（安全側）
    - PC のタイムゾーンが日本時間でないときは制限する（clock_ok）"""
    if now is None:
        if not clock_ok():
            return False
        now = datetime.now()
    if unlock_window_active(settings.get("emergency_unlock_day"), gate, now):
        return True
    gt = settings.get("gate_today") or {}
    if not gate_fresh(gt, now):
        return False
    if not gt.get("game_unlocked" if gate == "game" else "site_unlocked"):
        return False
    # 本体が書いた「次に制限へ戻る時刻」を過ぎたら、本体の次の書き直し（最大60秒後）を待たずに制限する
    # （21:00・解除の終わり・特例の終わりをちょうどで守る。2026-11-07 依頼者の承認）。
    # 日付が変わる 24:00 は gate_fresh（今日の判定か）で 0:00 ちょうどに制限になる
    lock_hm = norm_hm(gt.get(f"{gate}_lock_at")) if gt.get(f"{gate}_lock_at") else None
    if lock_hm and now.strftime("%H:%M") >= lock_hm:
        return False
    return True


# ---- 制限が始まる前のお知らせ（lock_notice.py。表示だけで、時間を延ばしたり解除したりはしない）----
# 依頼者の希望（2026-11-07）：21:00 などで急に止まらないよう、使っている最中に少し前から知らせる
NOTICE_LEAD_MIN = (10, 5)   # この分数前に1回ずつ、小さなお知らせと音
COUNTDOWN_MIN = 5           # 残りがこの分数以下になったら、始まる時刻まで小さな残り時間を出し続ける
NOTICE_SHOW_SEC = 8         # お知らせを出しておく秒数
END_OF_DAY = "24:00"        # 日付が変わる時刻（next_lock_at の戻り値。翌日の 0:00 のこと）


def _unlocked_at(gate: str, hm: str, *, goal_met: bool, tasks_done: bool, eu: dict | None,
                 exemptions, day: str) -> bool:
    """その日の hm の時点で、その制限が解放されているか（gate.gate_state と同じ組み立て）"""
    eu_on = eu_applies(eu, gate, day, hm)
    ex_on = any(in_window(hm, w["start"], w["end"]) for w in exemptions or [])
    if gate == "game":
        normal = goal_met and tasks_done and in_window(hm, GAME_WINDOW["start"], GAME_WINDOW["end"])
    else:
        normal = tasks_done
    return bool(normal or eu_on or ex_on)


def next_lock_at(gate: str, now: datetime, *, goal_met: bool, tasks_done: bool,
                 eu: dict | None = None, exemptions=None) -> str | None:
    """いま解放されている制限が、次に制限へ戻る時刻 "HH:MM"（今日の終わりまで解放なら END_OF_DAY＝"24:00"）。
    いま制限中なら None。
    gate は "game" か "site"。goal_met はゲームの勉強目標（時間帯を除く）を満たしているか。
    exemptions は gate.exemption_windows の [{start, end}]。
    制限に戻りうるのは「時間帯の終わり」だけ（ゲームの 21:00・承認された解除の終了・特例の終了）なので、
    それらの時刻を早い順に見て、最初に解放されていない時刻を返す"""
    day = now.date().isoformat()
    hm = now.strftime("%H:%M")
    kw = dict(goal_met=goal_met, tasks_done=tasks_done, eu=eu, exemptions=exemptions, day=day)
    if not _unlocked_at(gate, hm, **kw):
        return None
    ends = set()
    if gate == "game":
        ends.add(GAME_WINDOW["end"])
    eu = eu or {}
    if eu.get("date") == day and gate in (eu.get("gates") or ALL_GATES):
        ends.add(norm_hm(eu.get("end") or "23:59"))
    for w in exemptions or []:
        ends.add(norm_hm(w.get("end")))
    for t in sorted(e for e in ends if e and e > hm):
        if not _unlocked_at(gate, t, **kw):
            return t
    # 今日の終わりまで解放のまま → 日付が変わる 0:00 に制限へ戻る（ワーカーは今日の判定しか使わない＝gate_fresh）
    return END_OF_DAY


def lock_datetime(day, hm: str) -> datetime | None:
    """day（date）の "HH:MM" を日時に。"24:00" は翌日の 0:00。不正なら None"""
    if hm == END_OF_DAY:
        return datetime.combine(day, datetime.min.time()) + timedelta(days=1)
    hm = norm_hm(hm)
    if not hm:
        return None
    return datetime.strptime(f"{day.isoformat()} {hm}", "%Y-%m-%d %H:%M")


def worker_lock_at(settings: dict, gate: str, now: datetime | None = None) -> datetime | None:
    """お知らせ用：その制限が次に始まる日時（ワーカーと同じく SQLite の設定を読むだけ）。
    - 制限がオフの日・いま制限中のときは None
    - 本体の判定 gate_today の "<gate>_lock_at" を使う。判定が古くても承認された解除の時間帯の中なら、
      その終了時刻で制限に戻る（worker_unlocked と同じ考え方）"""
    if now is None:
        if not clock_ok():
            return None
        now = datetime.now()
    if not block_active(settings, gate, now) or not worker_unlocked(settings, gate, now):
        return None
    gt = settings.get("gate_today") or {}
    if gate_fresh(gt, now):
        hm = gt.get(f"{gate}_lock_at")
    else:
        hm = (settings.get("emergency_unlock_day") or {}).get("end") or "23:59"
    if not hm:
        return None
    at = lock_datetime(now.date(), str(hm))
    return at if at is not None and at > now else None


def notice_plan(lock_at: datetime | None, now: datetime, in_use: bool, shown: set) -> dict:
    """いつ何を出すか（表示だけの判断。制限そのものには関わらない）。
    戻り値 {"lead": 今出すお知らせの分（NOTICE_LEAD_MIN のどれか）か None,
            "countdown_sec": 残り秒（COUNTDOWN_MIN 分以下のときだけ）か None,
            "remaining_sec": 残り秒か None}
    - 対象（ゲーム・制限のサイト）を使っていないときは何も出さない
    - 残りが L 分以下になったら、まだ出していない最も小さい L のお知らせを1回だけ出す
      （20:57 に始めたら 10分前は飛ばして 5分前だけ）。出したら呼び出し側が shown に (lock_at, L) を足す"""
    out = {"lead": None, "countdown_sec": None, "remaining_sec": None}
    if lock_at is None or not in_use:
        return out
    remaining = (lock_at - now).total_seconds()
    if remaining <= 0:
        return out
    out["remaining_sec"] = remaining
    if remaining <= COUNTDOWN_MIN * 60:
        out["countdown_sec"] = remaining
    hit = [lead for lead in NOTICE_LEAD_MIN if remaining <= lead * 60]
    if hit and (lock_at, min(hit)) not in shown:
        out["lead"] = min(hit)
    return out
