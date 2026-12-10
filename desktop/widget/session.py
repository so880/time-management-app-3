# -*- coding: utf-8 -*-
"""計測の流れ（Qt を使わない。テストから直接呼べる）：始める・止める・何をやったか選ぶ・閉じる・再起動からの引き継ぎ、
本体へ送る記録の形と、返事の読み方。画面（app.py）はこの結果を見て表示と通信をするだけ。

記録（record）は {"task", "minutes", "at"}。返す記録はどれも先に控え（state の pending）に置いてあり、
本体が受け取ったら（または受け付けないと返したら）呼ぶ側が外す。at は計測を終えた時刻で、本体へ end_at として必ず送る
（本体は ping で確かめた区間のうち end_at の近くにあるものまでしか記録しない。送った時刻で数えると、
「あとで決める」で選ぶのに2分以上かかったときに 0分になっていた）。
"""
import time
from datetime import datetime

from . import state
from .clock import elapsed_seconds, record_minutes
from .tasks import DEFAULT_TASK

RECORD_CATEGORY = "勉強"
RECORD_BGM = "設定BGM"
FEATURES = ("auto",)   # 本体に知らせる「この小窓ができること」（auto＝自動の計測を扱える：widget/auto.py）


class TimerSession:
    """計測の状態。保存は state（quick_widget_session.json）。時刻は clock() で取る（テストで差し替える）"""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.running = False
        self.start_at = None     # 計測を始めた時刻（UNIX 秒）。経過時間はいつもここから数える（アプリと同じ）
        self.task = None         # 選んだタスク（None = あとで決める）
        self.awaiting = None     # 終了して「何をやった？」を選んでいる間の {"minutes", "at"}
        # 自動の計測の番号（本体の services/autotimer が始めたもの）。自動の計測は小窓では記録しない
        self.auto = None
        self.resume_auto = None  # 再起動で引き継ぐ自動の計測の番号（restore が入れる）

    # ---- 状態 ----
    def elapsed(self):
        return elapsed_seconds(self.start_at, self.clock())

    def can_start(self):
        return not self.running and self.awaiting is None

    def select(self, name):
        self.task = (name or "").strip() or None
        return self.task

    def ping_payload(self):
        running = self.running and self.start_at is not None
        # sent_at：この状態を作った時刻。本体は遅れて届いた古い状態で新しい状態を上書きしない
        payload = {"alive": True, "running": running, "sent_at": float(self.clock()),
                   "awaiting": self.awaiting is not None,   # 止めて、何をやったか選んでいる途中（記録はまだ）
                   "features": list(FEATURES)}
        if running:
            payload["task"] = self.task or ""
            payload["elapsed_sec"] = self.elapsed()
            payload["started_at"] = float(self.start_at)   # アプリはここから数える（1秒ずれない）
            if self.auto:
                payload["auto"] = self.auto
        return payload

    # ---- 始める・止める ----
    def start(self, resume_sec=0, auto=None, start_at=None):
        """始める。auto（自動の計測の番号）のときは start_at（本体が決めた開始の時刻）にさかのぼる"""
        if not self.can_start():
            return False
        now = self.clock()
        self.running = True
        self.auto = str(auto) if auto else None
        if self.auto and isinstance(start_at, (int, float)) and not isinstance(start_at, bool) and start_at <= now:
            self.start_at = float(start_at)
        else:
            self.start_at = now - max(0, resume_sec)
        self.save()
        return True

    def save(self):
        """計測中の状態を保存（10秒ごと・始めたとき）"""
        if self.running and self.start_at is not None:
            state.save_running(self.task, self.elapsed(), self.clock(), auto=self.auto)

    def _take(self):
        """計測を終えて (分数, 終えた時刻) を返す（止める・閉じるで共通）。分数は小数の秒から（1秒未満でも最低1分）"""
        now = self.clock()
        minutes = record_minutes(max(0.0, now - self.start_at))
        self.running = False
        return minutes, now

    def stop(self):
        """止める。("record", 記録)：タスクを選んであった（記録は控えに置いてある）／
        ("await", 分数)：何をやったか選ぶ（仮の記録を控えに置く）／("auto", 番号)：自動の計測（小窓では記録しない。
        本体が保留にして「何をしていましたか」を聞く）／None：計測していなかった"""
        if not self.running or self.start_at is None:
            return None
        if self.auto:
            auto, self.auto = self.auto, None
            self._take()
            state.clear_running()
            return ("auto", auto)
        minutes, now = self._take()
        if self.task is None:
            state.begin_await(minutes, now)
            self.awaiting = {"minutes": int(minutes), "at": now}
            return ("await", minutes)
        item = state.make_record(self.task, minutes, now)
        state.add_pending(item)
        return ("record", item)

    def stop_forced(self, cut_at=None):
        """本体が自動で止めた（ゲームを開いた・勉強ではない状態の本番の判定）：尋ねずに、cut_at（本体が決めた区切り。
        無ければ止めた時刻）までの分を記録する。項目を選んでいなければ「勉強」。
        ("record", 記録)：控えに置いた／("empty", 0)：記録する分が無い／("auto", 番号)：自動の計測（今までどおり
        小窓では記録しない）／None：計測していなかった"""
        if not self.running or self.start_at is None:
            return None
        if self.auto:
            return self.stop()
        now = self.clock()
        end = now
        if isinstance(cut_at, (int, float)) and not isinstance(cut_at, bool):
            end = min(now, max(self.start_at, float(cut_at)))
        minutes = record_minutes(max(0.0, end - self.start_at))
        self.running = False
        if minutes <= 0:
            self.reset()
            return ("empty", 0)
        item = state.make_record(self.task, minutes, end)
        state.add_pending(item)
        return ("record", item)

    def finish(self, task):
        """何をやったか選び終えた（task=None は「記録しない」）。記録（終えた時刻＝止めた時刻）か None を返す。
        仮の記録は本当の記録に置き換える（控えには残る＝送る前に強制終了されても失わない）"""
        aw, self.awaiting = self.awaiting, None
        if aw is None:
            return None
        item = state.make_record(task, aw["minutes"], aw["at"]) if task is not None else None
        state.settle_await(aw["at"], item)
        return item

    def reset(self):
        """記録し終えた：次の計測に備える"""
        state.clear_running()
        self.start_at = None
        self.task = None

    def close(self):
        """小窓を閉じる：送るべき記録の一覧を返す（計測中→その時点まで、選ぶ途中→「勉強」として）。
        どれも控えに置いてある（送れなければ次の起動で送り直す）"""
        out = []
        if self.running and self.start_at is not None and self.auto:
            self._take()   # 自動の計測は記録しない（本体が「閉じた」知らせの時刻までを保留にする）
            self.auto = None
        elif self.running and self.start_at is not None:
            minutes, now = self._take()
            if minutes > 0:
                item = state.make_record(self.task, minutes, now)
                state.add_pending(item)
                out.append(item)
        elif self.awaiting is not None:
            item = self.finish(DEFAULT_TASK)   # 何をやったか選ぶ前に閉じた：「勉強」として記録する
            if item is not None:
                out.append(item)
        self.running = False
        state.clear_running()
        return out

    # ---- 起動したとき ----
    def restore(self):
        """前回の計測（再起動で強制終了された等）の扱い。
        ("resume", 経過秒, タスク)：続きから計測する（呼ぶ側が select と start(resume_sec=…) をする）／
        ("idle", 送り直す記録があるか)"""
        data = state.load()
        sess = data.get("session")
        self.resume_auto = None
        if isinstance(sess, dict):
            plan = state.plan_restore(sess, self.clock())
            if plan[0] == "resume":
                self.resume_auto = str(sess.get("auto") or "") or None   # 自動の計測なら自動のまま続ける
                return plan
            # 長く止まっていた：止まった時点までを記録に回して終える（自動の計測は本体が保留にするので記録しない）
            data["session"] = None
            if plan[1] is not None and not sess.get("auto"):
                data["pending"].append(plan[1])
            state.write(data)
        return ("idle", bool(data["pending"]))


# ===== アプリ・スマホからの指示（GET /api/widget/command） =====
class CommandInbox:
    """指示の受け方（Qt を使わない）。本体は小窓が「受け取った」と返す（?ack=番号）まで同じ指示を渡し続けるので、
    同じ番号の指示は1回だけ実行する（問い合わせの返事が届かなくても、指示は失われない・二度実行しない）。
    何をやったか選んでいる間に届いた「開始」は覚えておき、選び終えたら始める。
    ただし後から「止めて」や別の指示が届いたら、覚えていた開始は捨てる（止めたのに勝手に始まらない）"""

    KEEP_IDS = 32

    def __init__(self):
        self.last_id = 0          # 最後に受け取った指示の番号（本体へ ack として返す）
        self._done = []           # 実行（または判断）済みの番号
        self.queued_start = None  # 選んでいる間に届いた「開始」のタスク名

    def decide(self, reply, running, awaiting, auto=None):
        """返事（dict / None）→ ("stop",) / ("auto_stop", 文)（本体が止めた自動の計測。文＝保留を作ったか・作らなかった理由）/
        ("forced_stop", {"reason", "cut_at"})（本体が自動で止めた手のタイマー：
        尋ねずに記録する）/ ("start", タスク名) / ("auto_start", タスク名, {"id", "started_at"}) /
        ("restart", タスク名)（自動の計測を止めて手のタイマーに切り替える）/ None（何もしない・開始を覚えた）。
        auto は今の自動の計測の番号（手のタイマー・止まっているときは None）。自動の計測を止める指示（auto_stop）は、
        同じ番号の自動の計測のときだけ実行する（手のタイマーを止めない）"""
        if not isinstance(reply, dict) or not (reply.get("stop") or reply.get("start")):
            return None
        cid = reply.get("id")
        if isinstance(cid, int) and cid > 0:
            self.last_id = cid
            if cid in self._done:
                return None       # 同じ指示がもう一度届いた（前の返事が届かなかった・ack の前）
            self._done = (self._done + [cid])[-self.KEEP_IDS:]
        self.queued_start = None  # 新しい指示が来た：前に覚えた開始は捨てる
        if reply.get("stop"):
            if not running:
                return None
            if reply.get("auto_stop"):
                if str(reply["auto_stop"]) != str(auto or ""):
                    return None
                if reply.get("auto_note"):
                    return ("auto_stop", str(reply["auto_note"]))   # 保留を作ったか・作らなかった理由を出す
                return ("stop",)
            if reply.get("record_reason"):
                forced = {"reason": str(reply["record_reason"]), "cut_at": reply.get("cut_at")}
                if reply.get("resume"):
                    forced["resume"] = True   # 席を離れて止めた：同じ項目のまま（▶ で続きから）
                return ("forced_stop", forced)
            return ("stop",)
        task = str(reply.get("start") or "").strip()
        if task and running and reply.get("replace_auto"):
            return ("restart", task)
        if not task or running:
            return None
        auto = reply.get("auto")
        if isinstance(auto, dict) and auto.get("id"):
            if awaiting:
                return None   # 何をやったか選んでいる途中：自動では始めない（本体は確かめが来なければ取りやめる）
            return ("auto_start", task, {"id": str(auto["id"]), "started_at": auto.get("started_at")})
        if awaiting:
            self.queued_start = task
            return None
        return ("start", task)

    def take_queued(self, can_start):
        """選び終えた：覚えていた開始のタスク名（始められないときは捨てて None）"""
        q, self.queued_start = self.queued_start, None
        return q if q and can_start else None


# ===== 本体へ送る記録・返事の読み方 =====
def record_payload(item):
    """POST /api/logs に送る中身。終えた時刻（end_at）を必ず付ける"""
    payload = {"content": item.get("task") or DEFAULT_TASK, "category": RECORD_CATEGORY,
               "minutes": max(1, int(item.get("minutes") or 1)), "bgm": RECORD_BGM}
    if item.get("at"):
        payload["end_at"] = float(item["at"])
    return payload


def should_retry(status):
    """送れなかった記録を、あとで送り直すか。status は HTTP の番号（つながらない・時間切れは 0）。
    本体が受け付けないと返した（4xx）ものは送り直しても同じなので捨てる"""
    return not (400 <= int(status or 0) < 500)


def recorded_minutes(item, reply):
    """本体が実際に記録した分数（返事の recorded_minutes。古い本体で欄が無ければ送った分数）"""
    if isinstance(reply, dict) and isinstance(reply.get("recorded_minutes"), (int, float)):
        return max(0, int(reply["recorded_minutes"]))
    return int(item.get("minutes") or 0)


def counted_note(reply):
    """記録の返事の counted（本体の services/counting.summary）→ (短い文, 詳しい文)。
    短い文は面の1行用「数えたのは 6分」、詳しい文は札用「計測 205分のうち、数えたのは 6分。数えなかった内訳：…」。
    全部数えた・古い本体で欄が無いときは ("", "")"""
    c = reply.get("counted") if isinstance(reply, dict) else None
    if not isinstance(c, dict) or int(c.get("uncounted_min") or 0) <= 0:
        return "", ""
    return f"数えたのは {int(c.get('credited_min') or 0)}分", str(c.get("text") or "")


def record_message(item, reply):
    """記録したあとに面に出す文（本体が記録した分数で書く）。数えなかった分があれば「数えたのは ○分」も出す
    （内訳は札：counted_ui。2026-12-01）"""
    sent = int(item.get("minutes") or 0)
    got = recorded_minutes(item, reply)
    task = item.get("task") or DEFAULT_TASK
    if got <= 0:
        why = reply.get("reason") if isinstance(reply, dict) else ""
        if why == "short":
            return "1分未満の計測なので記録しませんでした"
        return "記録できませんでした（本体が計測を確認できません。小窓と本体のつながりが切れていた可能性があります）"
    short, _full = counted_note(reply)
    if short:
        return f"「{task}」{got}分を記録・{short}"
    if got < sent:
        return f"「{task}」{got}分を記録（{sent}分のうち本体が確認できた分）"
    return f"「{task}」{got}分を記録しました"


def live_counted(live, elapsed_sec, auto=False):
    """計測中の (計測の分, 数えた分)（本体の ping の返事 live：services/counting.live_view）。
    計測の分は小窓の経過時間（いちばん新しい）、数えた分は本体の「いま止めたら数える分」（計測の分を超えない）。
    試運転・在席判定オフの日は計測した分＝数える分。live が無い（古い本体）・自動の計測（答えるまで数えない）なら None"""
    if auto or not isinstance(live, dict):
        return None
    measured = max(0, int(elapsed_sec or 0)) // 60
    credited = int(live.get("credited_min") or 0) if live.get("gating") else measured
    return measured, max(0, min(credited, measured))


def live_counted_text(live, elapsed_sec, auto=False, short=False):
    """「計測 25分／数えた 18分」（short なら「数えた 18分」）。出せなければ空"""
    pair = live_counted(live, elapsed_sec, auto)
    if pair is None:
        return ""
    return f"数えた {pair[1]}分" if short else f"計測 {pair[0]}分／数えた {pair[1]}分"


def forced_message(reason, item, reply):
    """本体が自動で止めて記録したあとに面に出す文（止めた理由＋止めた時刻（記録の区切り）＋本体が記録した分数）"""
    at = item.get("at")
    when = ""
    if isinstance(at, (int, float)) and not isinstance(at, bool) and at > 86400 * 2:
        when = f" {datetime.fromtimestamp(float(at)).strftime('%H:%M')} で"
    return f"{reason}ので{when}止めました。{record_message(item, reply)}"


def presence_mode_text(mode, since=""):
    """在席判定の段階（本体の ping の返事 presence_mode / presence_from）→「記録中」の横に出す短い文。
    trial（試運転：数え方はタイマーの分のまま）・on（本番：席にいた分だけを数える）。オフ・不明なら空"""
    if mode == "on":
        return "本番・席にいた分を数えます"
    if mode == "trial":
        try:
            _y, m, d = (int(x) for x in str(since or "").split("-"))
            return f"在席は試運転中（{m}/{d}から本番）"
        except ValueError:
            return "在席は試運転中"
    return ""
