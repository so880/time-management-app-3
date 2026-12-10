# -*- coding: utf-8 -*-
"""📷 在席の調整（10分）の合図の、小窓の側の決まり（Qt を使わない。テストから直接呼べる）。

本体は /api/widget/command の返事に calibration を付けてくる（services/calibration_cue.cue）：
  {"id", "run", "kind": phase/ended/done/redo, "sound": phase/end/redo/"", "sound_key", "title", "action",
   "detail", "next", "soon", ...}
- 札（小窓の近くの小さな窓。フォーカスを取らない）に、いまの段階・やること・残り時間・次の段階を出す
- 音は sound_key が新しくなったときだけ（段階の変わり目と終わり。同じ調整の同じ合図は1回だけ）
- 「×」で閉じた札は、合図の id が変わる（次の段階になる）まで出さない
- 本体が calibration を付けなくなったら（やめた・終わってしばらくたった）札を消す
"""
import math
import tempfile
import wave
from array import array
from pathlib import Path

# 音（自分で作る単純な音。ファイルは持たず、初めて鳴らすときに一時フォルダへ作る）
# （開始秒, 周波数 Hz, 大きさ）。どれも短く、静かに消える
TONES = {
    "phase": ((0.00, 880.00, 0.16), (0.16, 1174.66, 0.16)),                            # 次の段階へ（上がる2音）
    "end": ((0.00, 783.99, 0.15), (0.16, 987.77, 0.15), (0.32, 1174.66, 0.15)),         # 終わり（上がる3音）
    "redo": ((0.00, 987.77, 0.15), (0.22, 739.99, 0.15)),                               # やり直し（下がる2音）
}
TONE_SEC = 0.9
TONE_DECAY_SEC = 0.18
SAMPLE_RATE = 22050
KEEP_KEYS = 32


class CalibInbox:
    """合図の受け方：札を出す・消す・音を鳴らすかを決める"""

    def __init__(self):
        self._played = []        # 鳴らした (run, sound_key)
        self._closed_id = None   # 「×」で閉じた合図の id
        self.shown_id = None     # いま札に出している合図の id（なければ None）

    def decide(self, cue):
        """合図（dict / None）→ ("show", 合図, 鳴らす音の種類 or "") / ("hide",) / None（何もしない）"""
        if not isinstance(cue, dict) or not cue.get("id"):
            if self.shown_id is not None:
                self.shown_id = None
                return ("hide",)
            return None
        sound = ""
        key = (str(cue.get("run") or ""), str(cue.get("sound_key") or ""))
        if key[1] and cue.get("sound") and key not in self._played:
            self._played = (self._played + [key])[-KEEP_KEYS:]
            sound = str(cue["sound"])
        cid = str(cue["id"])
        if cid == self._closed_id:
            if self.shown_id is not None:
                self.shown_id = None
                return ("hide",)
            return ("sound_only", cue, sound) if sound else None
        self.shown_id = cid
        return ("show", cue, sound)

    def close(self):
        """「×」で閉じた（次の合図まで出さない）"""
        self._closed_id = self.shown_id
        self.shown_id = None


def card_texts(cue):
    """札の (見出し, やること, 残り時間などの説明, 次の段階の文)"""
    nxt = str(cue.get("next") or "")
    if nxt and cue.get("soon"):
        nxt = "まもなく" + nxt.replace("次：", "次の段階：", 1)
    return (str(cue.get("title") or ""), str(cue.get("action") or ""), str(cue.get("detail") or ""), nxt)


def make_tone(path, kind):
    """kind の音（TONE_SEC 秒・控えめな音量）を WAV で作る"""
    notes = TONES.get(kind) or TONES["phase"]
    rate = SAMPLE_RATE
    n = int(rate * TONE_SEC)
    buf = [0.0] * n
    for start, freq, amp in notes:
        i0 = int(start * rate)
        w = 2 * math.pi * freq / rate
        for k in range(n - i0):
            t = k / rate
            env = min(1.0, t / 0.006) * math.exp(-t / TONE_DECAY_SEC)   # 6ms で立ち上がり、すぐ消える
            buf[i0 + k] += amp * env * math.sin(w * k)
    fade = int(rate * 0.1)   # 最後の0.1秒で必ず0に（ぷつっと切れないように）
    for k in range(fade):
        buf[n - fade + k] *= 1.0 - k / fade
    pcm = array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in buf))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())
    return Path(path)


_tone_files = {}


def play_tone(kind, log=None):
    """鳴らして待たない（SND_ASYNC）。鳴らせなくても何もしない（Windows 以外・音が出ない PC）"""
    if not kind:
        return
    try:
        path = _tone_files.get(kind)
        if path is None or not path.exists():
            path = make_tone(Path(tempfile.gettempdir()) / f"focuscafe_calib_{kind}.wav", kind)
            _tone_files[kind] = path
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception as e:   # 音は合図の補助。鳴らせなくても札は出す
        if log is not None:
            log.warning("調整の合図の音を鳴らせませんでした: %s", e)
