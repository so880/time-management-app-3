"""APIの入出力の型（Pydantic。FastAPI公式の使い方に準拠）と、入力の確認の共通部品。

API の状態コードの決まり（本体のすべての API で共通）:
  404 … 対象が見つからない
  409 … 今の状態と合わない（実行中のタスクが無い・同じ申請がすでにある・小窓が計測中 など）
  422 … 入力の形式・範囲が正しくない（日付・時刻の形、上限を超える長さ、選べない値 など）。
        Pydantic の自動の確認も 422（main.py が detail を日本語の1文にそろえる）
  423 … 制限中のため受け付けない（解放条件を減らす変更・本体だけが書く設定 など）
  429 … 回数・間隔の上限（解除の申請）
  403 … 他のサイトからの書き込み（main.py の CSRF 対策）
  502 … 外部の連携（Google・AI など）の失敗
400 は使わない（Starlette が宛先ホストの拒否に返すものを除く）。
"""
from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import AfterValidator, BaseModel, Field

from . import policy


# ---------- 共通の型 ----------
def _check_date(v: str) -> str:
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise ValueError("日付は YYYY-MM-DD で指定してください") from None


def _check_hm(v: str) -> str:
    hm = policy.norm_hm(v)
    if hm is None:
        raise ValueError("時刻は 00:00〜23:59 の HH:MM で指定してください")
    return hm


def _check_hm_or_empty(v: str) -> str:
    return "" if not str(v or "").strip() else _check_hm(v)


def _check_date_or_empty(v: str) -> str:
    return "" if not str(v or "").strip() else _check_date(v.strip())


DateStr = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(_check_date)]   # "YYYY-MM-DD"
OptDateStr = Annotated[str, AfterValidator(_check_date_or_empty)]       # "YYYY-MM-DD" か ""（期限なし）
HHMM = Annotated[str, AfterValidator(_check_hm)]                         # "9:00" も受け、"09:00" にそろえる
OptHHMM = Annotated[str, AfterValidator(_check_hm_or_empty)]             # "HH:MM" か ""（時間帯なし）
MonthStr = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]     # "YYYY-MM"
Weekday = Annotated[int, Field(ge=0, le=6)]                              # 月=0 … 日=6
Level = Literal["full", "min"]                                           # 完了の段階（通常完了／5分着手）


def require_hm(v, label: str = "時刻") -> str:
    """API の中で時刻を確かめる（Pydantic の型を使えない古い入口用）。"HH:MM" にそろえて返す。不正なら 422"""
    hm = policy.norm_hm(v)
    if hm is None:
        raise HTTPException(status_code=422, detail=f"{label}は 00:00〜23:59 の HH:MM で入力してください（{v}）")
    return hm


# ---------- 入力の型 ----------
class ChooseBody(BaseModel):
    """ルーレット結果から実行タスクを選んで集中モードを開始する"""
    category: Literal["勉強", "気分転換"]
    task: str = Field(min_length=1)
    # シートのやることの ID（シートの行から集中モードで始めたとき。2026-12-03）
    sheet_task_id: str = Field(default="", max_length=20)


class ReviewBody(BaseModel):
    """ふりかえりの保存（すべて任意）"""
    save_details: bool = True   # False=スキップ（記録のみ）
    done_text: str = ""
    progress: str = ""          # "1"〜"5" または ""（未記入）
    focus: str = ""
    satisfaction: str = ""
    remove_mustdo: bool = False  # 「終わったのでリストから消す」


class WidgetPing(BaseModel):
    """小窓（quick_widget.py）からの生存通知。小窓は {"alive": true, "running": ...} を送り、
    計測中だけ task / elapsed_sec を付ける（alive など知らない項目は無視する）"""
    running: bool = False
    task: str = ""
    elapsed_sec: int = 0        # 小窓の計測開始からの経過秒（本体で 0〜MAX_LOG_MINUTES 分に収める）
    # 計測を始めた時刻（UNIX 秒・小数あり）。再起動で引き継いだ計測は「今 − 引き継いだ経過秒」。
    # アプリと小窓が同じ時刻から floor(今 − started_at) を数えるので、表示が1秒ずれない（古い小窓は送らない）
    started_at: float | None = None
    # 小窓がこの状態を作った時刻（UNIX 秒）。本体はこれより古い状態を後から受け取っても使わない
    # （遅れて届いた計測中の ping が、終了の知らせを上書きしないように）。古い小窓は送らない
    sent_at: float | None = None
    # 止めたあと「何をやったか」を選んでいる途中か（記録はまだ。アプリに「小窓で記録を選んでください」と出す）
    awaiting: bool = False
    # 計測中の自動の計測の番号（services/autotimer。手のタイマー・古い小窓は空）
    auto: str = Field(default="", max_length=64)
    # 小窓ができること（"auto"＝自動の計測を扱える）。古い小窓は送らない
    features: list[str] = Field(default_factory=list, max_length=16)


class AutoTimerPc(BaseModel):
    """pc_tracker が約10秒ごとに送る PC の様子（自動のタイマー用。ワーカーの合言葉つき）"""
    game: bool = False          # ゲームを開いている（blocker.is_target。裏で常駐するランチャーだけなら False）
    video: bool = False         # 動画サイト（制限のサイト）のウィンドウが開いている
    game_name: str = Field(default="", max_length=120)


class AutoTimerAnswer(BaseModel):
    """自動の計測の保留への答え。choice：study（勉強）／habit（今日の習慣。habit に名前）／no（勉強ではなかった）"""
    id: str = Field(min_length=1, max_length=64)
    choice: str = Field(min_length=1, max_length=10)
    habit: str = Field(default="", max_length=200)


class AutoTimerConfig(BaseModel):
    enabled: bool


class WidgetStart(BaseModel):
    """アプリから小窓のタイマーを開始させる。
    task が空のときは本体が 422「task を指定してください」を返す（既定値は空のまま）"""
    task: str = ""
    # シートのやることの ID（シートの行の ▶ から始めたとき。2026-12-03）。記録が届いたら結び付ける（sheet_sync）
    sheet_task_id: str = Field(default="", max_length=20)


class LogBody(BaseModel):
    """履歴の追加（クイックスタート小窓などの外部連携用の入り口）"""
    content: str
    category: str = "勉強"
    minutes: int = 0
    bgm: str = "設定BGM"
    done_text: str = ""
    progress: str = ""
    focus: str = ""
    satisfaction: str = ""
    note: str = ""
    # 計測を終えた時刻（UNIX 秒・任意）。小窓が送れなかった記録を後で送り直すときに付ける。
    # 無ければ受け取った時刻を終わりとみなす
    end_at: float | None = None
    # シートのやることの ID（小窓で選んだとき：widget_pick。古い小窓は送らない）
    sheet_task_id: str = Field(default="", max_length=20)


class StatePatch(BaseModel):
    """今日の状態のうち、画面から変えてよい項目（それ以外の項目は 422）"""
    model_config = {"extra": "forbid"}
    page: Literal["dashboard", "active", "review", "sos"] | None = None
    target_value: int | None = Field(None, ge=0, le=24 * 60)
    target_locked: bool | None = None
