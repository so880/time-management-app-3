"""定数・初期設定・各種パス。

DEFAULT_SETTINGS は新しい DB（settings が空）に入れる初期設定。
"""
import functools
import importlib.util
import types
from pathlib import Path

# === パス：このファイルの場所（backend/app/）を基準にする ===
# どこから起動しても必ず backend/data/ を使う
_BASE_DIR = Path(__file__).resolve().parent.parent  # .../backend
DATA_DIR = _BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_FILE = DATA_DIR / "focus_cafe.db"
ROOT_DIR = _BASE_DIR.parent                         # アプリのフォルダ（C:\Life_app）
LOG_DIR = ROOT_DIR / "logs"                         # ログ・ワーカーとのやり取りのファイル（ワーカー側は appctl.LOGS）
DESKTOP_DIR = ROOT_DIR / "desktop"                  # PC に常駐するプログラム（ワーカー・起動役・小窓。appctl.DESKTOP_DIR）


@functools.cache
def appctl() -> types.ModuleType:
    """起動役の共通部品 appctl.py（desktop/ にある）を、import の検索パスを変えずに読み込む。
    小窓の起動に使う Python（widget_python）など、ワーカーと本体で同じものを使うとき"""
    spec = importlib.util.spec_from_file_location("appctl", DESKTOP_DIR / "appctl.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# === 定数 ===
DEFAULT_STUDY_TARGET_MIN = 180   # 今日の勉強目標（分）の既定値。日付が変わったときもこの値に戻す
GAME_LIST = ["イナイレ", "スト６", "バウンティ", "ドラゴンボールスクアドラ"]
SOS_LIST = ["瞑想", "深呼吸", "腹筋30回", "昼寝", "読書", "Geminiと話す"]
SHORT_TASK_THRESHOLD_MIN = 40   # これ以下（分）の勉強は「短い課題」（集中モードに「終了してもう1回抽選」を出す。画面が GET /api/policy で読む）
GOAL_CAP = 6                    # 目標の日付の数の上限（見やすさのため。画面が GET /api/policy で読む）
# ルーレット項目の「締め切り」の境目（2026-11-08 依頼者の決定）：期限切れ〜今日からこの日数後まで（この日を含む）。
# 2026-12-07 からのルーレットの順番（今日の必須 → シートの1段目 → この日数以内 → それより先 → 期限なし）は logic.roulette_candidates
ROULETTE_DEADLINE_DAYS = 7
JOB_STATUSES = ["気になる", "ES提出", "Webテスト", "日程調整", "面接", "内定", "お見送り"]   # 就活の状況（jobs_api）

# ゲームができる時間帯は backend/app/policy.py（GAME_WINDOW）に集約

# === 初期設定（新しい DB のときだけ使う） ===
DEFAULT_SETTINGS = {
    "study_dur_min": 30,   # 勉強タスクのランダム所要時間（最短・分）※30分固定
    "study_dur_max": 60,   # 勉強タスクのランダム所要時間（最長・分）
    "daily_routine": [     # 曜日別の「勉強できる時間帯」(複数OK・月=0 ... 日=6)
        [{"start": "09:00", "end": "22:00"}],
        [{"start": "09:00", "end": "22:00"}],
        [{"start": "09:00", "end": "22:00"}],
        [{"start": "09:00", "end": "22:00"}],
        [{"start": "09:00", "end": "22:00"}],
        [{"start": "10:00", "end": "23:00"}],
        [{"start": "10:00", "end": "23:00"}],
    ],
    "goals": [],           # 目標（可変個。{"name", "date", "hours"}。画面で追加する）
    # --- ゲームブロック機能 ---
    "block_enabled": True,        # ブロック機能のON/OFF
    "block_process_list": [],     # ブロック対象のプロセス名
    "bg_url": "https://images.unsplash.com/photo-1497935586351-b67a49e012bf?q=80&w=2000&auto=format&fit=crop",
    "bg_mode": "カフェ画像",
    "bg_history": [],       # 過去にアップロードした画像ファイル名の履歴
    "bg_current_file": "",  # 現在選択中のアップロード画像ファイル名
    "snd_cafe_url": "e_04ZrNroTo",   # 環境音「カフェ」のYouTube URL/ID
    "snd_chat_url": "bZ2XhA_kXYQ",   # 環境音「雑踏」のYouTube URL/ID
    "snd_relax_url": "vPhg6sc1Mk4",  # 環境音「波と鯨」のYouTube URL/ID
    # 勉強の抽選項目（旧 study_list / focus_study_list）は assignments テーブル（ルーレット項目）へ移行済み
    "refresh_list": [      # 気分転換の抽選項目（画面で編集する）
        "ストレッチ", "散歩", "読書", "仮眠", "深呼吸", "机の掃除", "水を飲む"
    ]
}
