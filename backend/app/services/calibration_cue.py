"""📷 在席の調整（10分）の合図（2026-11-26 依頼者の要望：作業中でも、段階の変わり目と終わりに気づけるように）。

調整の段階と長さ・判定（基準の案の作り方）は services/presence（CALIBRATION_PHASES・suggest_thresholds）のまま。
ここは「いま何をすればよいか」の文を作るだけで、判定・数え方・制限には関係しない。

- presence_api が調整を始めた・やめた・終えた（結果を保存した）ときに知らせる（note_start / note_stop / note_result）
- 小窓は /api/widget/command（1秒ごと。DB を使わない）の返事の calibration でこれ（cue）を受け取り、
  小窓の近くに小さな札を出す。音は sound_key が変わったときだけ（段階の変わり目と終わり。最初の段階では鳴らさない）
- 終わったあと：結果を保存する前（アプリの調整のページが開いていないと保存されない）は「時間が終わりました」、
  保存したら「終わりました」／「やり直しが必要です」。どちらも同じ sound_key（end）なので、音は1回だけ

メモリだけ（本体は1つのプロセスで動く前提。_lock で守る）。本体を再起動すると消える（調整そのものも消える）
"""
import threading

from .. import policy
from . import presence

ENDED_SHOW_SEC = 30 * 60     # 結果を保存しないまま「時間が終わりました」を出し続ける長さ
RESULT_SHOW_SEC = 10 * 60    # 結果（終わりました・やり直し）を出す長さ
SOON_SEC = 15                # 段階の残りがこれ以下なら「まもなく次へ」として目立たせる
LEAVE_FP_MAX = 0.02          # 席を離れた段階で顔ありになってよい割合（presence.suggest_thresholds と同じ値）

PHASE_LABEL = {"sit": "座る", "notes": "手元を見る", "edges": "画面の端を見る", "leave": "席を離れる",
               "cover": "カバーを閉じる"}
# 合図の文（画面の案内 presence.CALIBRATION_PHASES の guide は変えない。ほかのアプリで作業している人向けに言い足す）
PHASE_ACTION = {
    "sit": "いつもの姿勢で座って、そのまま作業を続けてください（カメラに顔が映る向きで）",
    "notes": "手元のノート・資料を見てください（下を向く）",
    "edges": "画面の端（左右・上下）を順に見てください",
    "leave": "席を離れてください（カメラに映らない所へ。次の段階になったら音でお知らせします）",
    "cover": "席に戻って、カメラのカバーを閉じてください（無ければ手でふさぐ）",
}
APP_PLACE = "アプリの「その他 › 在席判定・カメラ」"
BACK_TO_SEAT = "カメラのカバーを開けて、席に戻ってください"

_lock = threading.Lock()
_state: dict = {"started": 0.0, "result": None, "result_at": 0.0}


def reset() -> None:
    """メモリを空にする（テスト用・本体のメモリの片づけ）"""
    with _lock:
        _state.update({"started": 0.0, "result": None, "result_at": 0.0})


def note_start(started_ts: float) -> None:
    with _lock:
        _state.update({"started": float(started_ts), "result": None, "result_at": 0.0})


def note_stop() -> None:
    reset()


def note_result(suggestion: dict, at_ts: float) -> None:
    """調整を終えて結果を保存した（presence_api.calibration_finish）"""
    with _lock:
        if not _state["started"]:
            return
        _state.update({"result": outcome(suggestion), "result_at": float(at_ts)})


def outcome(suggestion: dict) -> dict:
    """基準の案（presence.suggest_thresholds）→ {"ok": やり直しが要らないか, "reason": やり直しの理由, "notes": 注意}。
    案の作り方・当てはめ方は変えない（合図と画面の見出しに使うだけ）。やり直しにするのは：
    席にいる段階のサンプルが無い／いつもの姿勢で顔ありの割合が PRESENCE_RATIO 未満／席を離れても顔ありになった"""
    sug = suggestion if isinstance(suggestion, dict) else {}
    rates = sug.get("rates") or {}
    counts = sug.get("counts") or {}
    notes = [str(n) for n in (sug.get("notes") or [])]
    present_n = sum(int(counts.get(p[0]) or 0) for p in presence.CALIBRATION_PHASES if p[3])
    sit, leave = rates.get("sit"), rates.get("leave")
    reason = ""
    if counts and present_n == 0:
        reason = "席にいる段階のサンプルがありませんでした（カメラが使えない・ワーカーが止まっている）"
    elif sit is None or sit < policy.PRESENCE_RATIO:
        pct = "-" if sit is None else f"{round(float(sit) * 100)}%"
        reason = (f"いつもの姿勢で顔が見つかった割合が {pct} でした（半分以上が必要です）。"
                  "「カメラの映り方を確かめる」でカメラの向き・高さを直してください")
    elif leave is not None and leave > LEAVE_FP_MAX:
        reason = (f"席を離れていても顔ありになりました（{round(float(leave) * 100)}%）。"
                  "離れる段階では、カメラに映らない所へ移ってください")
    return {"ok": not reason, "reason": reason, "notes": notes}


def _fmt(sec: int) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def cue(now_ts: float) -> dict | None:
    """小窓に出す合図（調整の間と、終わった直後だけ。それ以外は None）。
    {id, run, kind: phase/ended/done/redo, sound: phase/end/redo/"", sound_key, title, action, detail,
     index, total, phase_remaining_sec, remaining_sec, next, soon}"""
    with _lock:
        started, result, result_at = _state["started"], _state["result"], _state["result_at"]
    if not started:
        return None
    run = str(int(started * 1000))
    phases = presence.CALIBRATION_PHASES
    total = len(phases)
    base = {"run": run, "total": total, "index": total, "phase_remaining_sec": 0, "remaining_sec": 0,
            "next": "", "soon": False, "detail": ""}
    if result is not None:
        if now_ts - result_at > RESULT_SHOW_SEC:
            return None
        if result["ok"]:
            detail = f"基準の案ができました。{APP_PLACE}で「この基準を当てはめる」を押すと使われます"
            if result["notes"]:
                detail += "（" + "／".join(result["notes"]) + "）"
            return {**base, "id": f"{run}:done", "kind": "done", "sound": "end", "sound_key": "end",
                    "title": "在席の調整が終わりました", "action": BACK_TO_SEAT, "detail": detail}
        return {**base, "id": f"{run}:redo", "kind": "redo", "sound": "redo", "sound_key": "end",
                "title": "在席の調整：やり直しが必要です", "action": BACK_TO_SEAT,
                "detail": f"{result['reason']}。直したら、{APP_PLACE}でもう一度「調整を始める」を押してください"}
    elapsed = now_ts - started
    ph = presence.calibration_phase(elapsed)
    if ph is None:
        if elapsed - presence.CALIBRATION_TOTAL_MIN * 60 > ENDED_SHOW_SEC:
            return None
        return {**base, "id": f"{run}:ended", "kind": "ended", "sound": "end", "sound_key": "end",
                "title": "在席の調整：時間が終わりました", "action": BACK_TO_SEAT,
                "detail": f"結果は{APP_PLACE}に出ます（ページを開くと結果を保存します）"}
    i = ph["index"]
    name = ph["name"]
    nxt = (f"次：{PHASE_LABEL.get(phases[i + 1][0], phases[i + 1][0])}" if i + 1 < total
           else "次：終わり（カバーを開けて席に戻る）")
    return {**base, "id": f"{run}:p{i}", "kind": "phase", "sound": "phase" if i > 0 else "",
            "sound_key": f"p{i}" if i > 0 else "",
            "title": f"在席の調整 {i + 1}/{total}：{PHASE_LABEL.get(name, name)}",
            "action": PHASE_ACTION.get(name, ph["guide"]), "index": i,
            "phase_remaining_sec": ph["phase_remaining_sec"], "remaining_sec": ph["remaining_sec"],
            "detail": f"この段階はあと {_fmt(ph['phase_remaining_sec'])}（全体の残り {_fmt(ph['remaining_sec'])}）",
            "next": nxt, "soon": ph["phase_remaining_sec"] <= SOON_SEC}
