"""📏 計測した分のうち「数える分（席にいた時間）」と、数えなかった分の理由を、画面に見せる形にする（読むだけ）。

2026-12-01：205分計測して6分しか数えられなかった日に、数えていないことと理由がどの画面にも出ていなかった。
数え方そのもの（1分の判定・数えるかの決まり）は services/presence（定数は policy.PRESENCE_*）のままで、ここでは変えない。
ここは presence.minute_detail の結果に「数えなかった理由」を付けて、
- 止めたあと：summary（計測 ○分のうち数えた ○分・数えなかった内訳）
- 計測中：live_view（計測 ○分／数えた ○分・いま数えているか・何分前から数えていないか・理由と次にすること）
を作るだけ。どの画面（小窓・アプリの集中モード・ホーム・ふりかえり）もこの2つを使う。

数えなかった理由（1分ごと。presence の状態から）
  camera_off … カメラ停止（授業・面接などの前後・特例・カメラ停止の習慣の時間。カメラを開かないので記録が無い分）
  away       … 席にいない（A。2分以下で前後が席にいた分なら数える）
  dark       … 暗すぎる（D）
  no_camera  … カメラが使えない（N のうちカメラ停止の時間でない分：接続・他のアプリ・始めた直後の端など）
  photo      … 写真の疑い（L：5分間、顔が動かず操作も無かった）
  not_study  … 勉強ではない状態（X：本番の判定）
"""
from datetime import datetime

from sqlalchemy.orm import Session

from .. import clock, crud, policy
from . import camera_windows, presence

REASONS = (   # (理由, 画面の言葉, 次にすること)。並びは内訳を出す順
    ("camera_off", "カメラ停止", "授業・面接などの前後はカメラを使いません。この間の分は数えません"),
    ("away", "席にいない", "席に戻ると、また数えます"),
    ("dark", "暗すぎる", "カメラのカバーを開けるか、部屋を明るくしてください"),
    ("no_camera", "カメラが使えない",
     "カメラの接続と、ほかのアプリ（通話など）がカメラを使っていないかを確かめてください"),
    ("photo", "写真の疑い", "5分間、顔が動かず操作もありませんでした。キーボードかマウスを使うと、また数えます"),
    ("not_study", "勉強ではない状態", "スマホを置く・姿勢を戻すと、また数えます"),
)
REASON_LABEL = {code: label for code, label, _hint in REASONS}
REASON_HINT = {code: hint for code, _label, hint in REASONS}
OTHER = ("other", "1分未満の端数")   # 秒の切り捨てで生じる差（理由のある分が無いとき）
SETTLE_SEC = 15   # 1分の判定が出そろうまでの待ち（ワーカーは約10秒ごとにまとめて送る）。これより新しい分は「判定中」


def _reason(key: str, hm: str, windows: list[dict] | None) -> str:
    if key == "X":
        return "not_study"
    if key == "L":
        return "photo"
    if key == "A":
        return "away"
    if key == "D":
        return "dark"
    if key == "N":
        return "camera_off" if windows and camera_windows.in_any(hm, windows) else "no_camera"
    return OTHER[0]


def minute_reasons(db: Session, intervals: list[tuple[float, float]], settings: dict | None = None) -> list[dict]:
    """区間の1分ごとの [{"day", "hm", "sec", "state", "counted", "reason"}]（古い順。reason は数えなかった分だけ）。
    カメラを開かない時間帯は、記録の無い分（N）を数えなかった日だけ読む"""
    windows: dict[str, list[dict]] = {}
    out = []
    for day, hm, sec, key, counted in presence.minute_detail(db, intervals, settings):
        reason = ""
        if not counted:
            if key == "N" and day not in windows:
                windows[day] = camera_windows.no_camera_windows(db, day)
            reason = _reason(key, hm, windows.get(day))
        out.append({"day": day, "hm": hm, "sec": sec, "state": key, "counted": counted, "reason": reason})
    return out


def split_minutes(total: int, seconds: dict[str, float]) -> dict[str, int]:
    """数えなかった分の合計 total（分）を、理由ごとの秒数の割合で分ける（合計が total になるよう、端数は大きい順に）。
    理由のある秒が無いときは「1分未満の端数」にまとめる"""
    total = max(0, int(total))
    pos = {k: float(v) for k, v in seconds.items() if v > 0}
    if total <= 0:
        return {}
    if not pos:
        return {OTHER[0]: total}
    whole = sum(pos.values())
    raw = {k: total * v / whole for k, v in pos.items()}
    out = {k: int(v) for k, v in raw.items()}
    left = total - sum(out.values())
    for k in sorted(raw, key=lambda k: (-(raw[k] - out[k]), -pos[k], k))[:left]:
        out[k] += 1
    return {k: v for k, v in out.items() if v > 0}


def _items(parts: dict[str, int]) -> list[dict]:
    order = [c for c, _l, _h in REASONS] + [OTHER[0]]
    labels = {**REASON_LABEL, OTHER[0]: OTHER[1]}
    return [{"code": c, "label": labels[c], "minutes": parts[c]} for c in order if parts.get(c)]


def summary_text(measured: int, credited: int, items: list[dict]) -> str:
    """「計測 205分のうち、数えたのは 6分。数えなかった内訳：カメラ停止 128分・席にいない 70分」"""
    measured, credited = max(0, int(measured)), max(0, int(credited))
    if measured <= 0:
        return ""
    if credited >= measured:
        return f"計測 {measured}分をすべて数えました"
    text = f"計測 {measured}分のうち、数えたのは {credited}分"
    if items:
        text += "。数えなかった内訳：" + "・".join(f"{x['label']} {x['minutes']}分" for x in items)
    return text


def summary(db: Session, intervals: list[tuple[float, float]], measured_min: int, credited_min: int,
            settings: dict | None = None) -> dict:
    """記録した計測（record_session の結果）の見せ方：計測 measured_min 分のうち数えた credited_min 分と、
    数えなかった分の理由の内訳 {"measured_min", "credited_min", "uncounted_min", "uncounted": [{code, label, minutes}],
    "text"}。分数は記録と同じもの（ここで数え直さない）。内訳はその分数の差を理由ごとの秒の割合で分ける"""
    secs: dict[str, float] = {}
    if intervals and measured_min > credited_min:
        for m in minute_reasons(db, intervals, settings):
            if not m["counted"]:
                secs[m["reason"]] = secs.get(m["reason"], 0.0) + m["sec"]
    uncounted = max(0, int(measured_min) - int(credited_min))
    items = _items(split_minutes(uncounted, secs))
    return {"measured_min": int(measured_min), "credited_min": int(credited_min), "uncounted_min": uncounted,
            "uncounted": items, "text": summary_text(measured_min, credited_min, items)}


def _minute_end(day: str, hm: str) -> float:
    return datetime.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M").timestamp() + 60


def live_view(db: Session, intervals: list[tuple[float, float]], now_ts: float | None = None,
              settings: dict | None = None) -> dict:
    """計測中の様子（いま止めたら数える分と、いま数えているか）。
    {"gating", "mode", "measured_min", "credited_min", "measured_today_min", "credited_today_min",
     "counting", "reason", "reason_label", "since_min", "message", "hint", "detail", "uncounted"}
    - measured / credited：区間（本体が確かめた計測）の分と、そのうち数える分（いま止めたら数える分）。
      *_today は今日の 0時以降の分だけ（0時をまたぐ計測で、ホームの「今日」に前日の分を足さない）
    - counting：いま数えているか。判定の出そろった最後の分が数えない分なら False。カメラを開かない時間
      （camera_off）・カメラが使えない（no_camera）は、その分の判定を待たずに False
    - since_min：判定の出そろった分のうち、最後から続けて数えていない分の数（「○分前から数えていません」）
    - message：数えていないときの文（アプリに出す）。short：小窓の1行用の短い文（橙の注意）。hint：次にすること
    試運転・在席判定オフの日は数え方が計測した分のままなので counting は True（勉強ではない状態 X だけは数えない）"""
    now_ts = clock.timestamp() if now_ts is None else now_ts
    settings = crud.get_all_settings(db) if settings is None else settings
    day = clock.today_str()
    gating = presence.gating_on(settings, day)
    mode = presence.mode_info(settings, day)
    mins = minute_reasons(db, intervals, settings)
    measured = sum(m["sec"] for m in mins)
    credited = sum(m["sec"] for m in mins if m["counted"])
    measured_today = sum(m["sec"] for m in mins if m["day"] == day)
    credited_today = sum(m["sec"] for m in mins if m["day"] == day and m["counted"])
    settled = [m for m in mins if _minute_end(m["day"], m["hm"]) <= now_ts - SETTLE_SEC]
    # 判定の出そろった最後の分から、同じ理由で続けて数えていない分の数（理由が変わったところで止める）
    streak, reason = 0, ""
    for m in reversed(settled):
        if m["counted"] or (reason and m["reason"] != reason):
            break
        reason = m["reason"]
        streak += 1
    prev_counted = len(settled) > streak and settled[-streak - 1]["counted"]
    detail = ""
    if gating:
        st = presence.status_now(db, now_ts, settings)
        now_reason = {"paused": "camera_off", "unavailable": "no_camera"}.get(st["code"], "")
        if now_reason:
            # カメラを開かない時間・カメラが使えないは、その分の判定を待たずに出す
            if now_reason != reason:
                streak = 0
            reason, detail = now_reason, st["label"]
        elif reason == "no_camera" and st["code"] in ("ok", "no_face", "dark"):
            reason, streak = "", 0   # カメラはもう写っている（始めた直後の端など）：次の分の判定を待つ
    counting = not reason
    message = short = hint = ""
    if not counting:
        label = REASON_LABEL.get(reason, OTHER[1])
        message = f"{label}（{streak}分前から）・今は数えていません" if streak else f"{label}・今は数えていません"
        short = f"{label}・{streak}分前から数えていません" if streak else message   # 小窓の1行用
        hint = REASON_HINT.get(reason, "")
        if reason == "away" and prev_counted and streak <= policy.PRESENCE_ALLOWED_ABSENCE_MIN:
            hint = f"{policy.PRESENCE_ALLOWED_ABSENCE_MIN}分以内に席に戻れば、離れていた分も数えます"
    m_min, c_min = presence.sec_to_min(measured), presence.sec_to_min(credited)
    secs: dict[str, float] = {}
    for m in mins:
        if not m["counted"]:
            secs[m["reason"]] = secs.get(m["reason"], 0.0) + m["sec"]
    return {"gating": gating, "mode": mode["mode"], "mode_label": mode["mode_label"],
            "measured_min": m_min, "credited_min": c_min,
            "measured_today_min": presence.sec_to_min(measured_today),
            "credited_today_min": presence.sec_to_min(credited_today),
            "counting": counting, "reason": reason, "reason_label": REASON_LABEL.get(reason, ""),
            "since_min": streak, "message": message, "short": short, "hint": hint, "detail": detail,
            "uncounted": _items(split_minutes(max(0, m_min - c_min), secs))}
