"""テスト用の作りものの Apps Script（シートの口だけ。本物の Google には触れない）。

gcal_sync._post_gas に差し替えて使う。sheet_app_view・task_add_minutes・task_complete・task_pending_clear・memo_add・
sheet_cap_set・phone_sync を、本物（gas/sheet_api.gs）と同じ返事の形で返す。
mode で、通信切れ・返事が消える（実行はした）・busy・上限・古い Apps Script・スマホの合言葉・SHEET_ID なし・見出しの変更を再現する。
"""
import copy

from app import http_json

TOKEN = "pc-test-token"


class FakeGas:
    def __init__(self, today: str):
        self.today = today          # Apps Script の「今日」（東京）
        self.version = "2026-12-03b"
        self.cap = 90
        self.tasks: list[dict] = []
        self.events: list[dict] = []
        self.pending: list[dict] = []
        self.memos: list[str] = []
        self.done: list[dict] = []
        self.reqs: dict[str, dict] = {}   # req_id → 前の返事（同じ req_id は2回実行しない）
        self.calls: list[dict] = []
        self.mode = ""              # offline／lose_reply／busy／quota／old／phone_token／not_set／headers／row_moved
        self.mode_once = False      # True なら1回だけその mode にする

    def task(self, tid, name, tier=1, **kw):
        t = {"id": tid, "name": name, "category": kw.pop("category", "大学"), "status": "未着手", "due": "",
             "due_time": "", "do_date": "", "estimate": None, "done_min": 0, "next_step": "", "tier": tier,
             "reasons": kw.pop("reasons", ["やる日"] if tier == 1 else []), "per_day": None, "today_min": None,
             "pending_done": False, "cal_id": "", "dup": False}
        t.update(kw)
        self.tasks.append(t)
        return t

    def _find(self, tid):
        return [t for t in self.tasks if t["id"] == tid]

    def __call__(self, url, payload, timeout=60):
        self.calls.append(copy.deepcopy(payload))
        mode = self.mode
        if self.mode_once:
            self.mode, self.mode_once = "", False
        action = payload.get("action")
        if mode == "offline":
            raise http_json.HttpError("timed out")
        if payload.get("token") != TOKEN:
            return {"ok": False, "error": "bad token (script " + self.version + ")"}
        if mode == "phone_token":
            return {"ok": False, "error": "unknown action"}
        if mode == "old" and action in ("sheet_app_view",):
            return {"ok": False, "error": "unknown action"}
        if action == "phone_sync":
            return {"ok": True, "proto": 2, "version": "2026-12-01a" if mode == "old" else self.version,
                    "timer": {}, "inbox": []}
        if action == "sheet_app_view":
            base = {"version": self.version, "sheet_api": 2, "date": self.today}
            if mode == "not_set":
                return {"ok": False, "error": "スクリプト プロパティ SHEET_ID が未設定です", "code": "not_set", **base}
            if mode == "headers":
                return {"ok": False, "error": "タブ「やること」に見出しがありません：目安(分)", "code": "sheet", **base}
            if mode == "quota":
                return {"ok": False, "error": "Service invoked too many times for one day: properties.", "code": "sheet"}
            counts = {}
            for t in self.tasks:
                counts[t["id"]] = counts.get(t["id"], 0) + 1
            tasks = [{**t, "dup": counts[t["id"]] > 1, "pending_done": any(p["id"] == t["id"] for p in self.pending)}
                     for t in self.tasks if t["status"] != "完了"]
            return {"ok": True, **base, "cap_min": self.cap, "tasks": copy.deepcopy(tasks),
                    "events": copy.deepcopy(self.events), "events_error": "", "memo_new": len(self.memos),
                    "pending": [{**p, "exists": bool(self._find(p["id"]))} for p in self.pending]}
        # ここから書く口（req_id が要る・同じ req_id は前の返事）
        req = payload.get("req_id")
        if not req:
            return {"ok": False, "error": "req_id required"}
        if req in self.reqs:
            return {**self.reqs[req], "duplicate": True}
        if mode == "busy":
            return {"ok": False, "error": "busy. try again later"}
        if mode == "quota":
            return {"ok": False, "error": "Service invoked too many times for one day: properties."}
        if mode == "row_moved":
            return {"ok": False, "error": "row moved: " + str(payload.get("id"))}
        if mode == "headers":
            return {"ok": False, "error": "タブ「やること」に見出しがありません：やった時間(分)"}
        r = self._write(action, payload)
        if r.get("ok"):
            self.reqs[req] = r
        if mode == "lose_reply":
            raise http_json.HttpError("connection reset")   # Apps Script は実行した・返事だけ届かない
        return r

    def _write(self, action, p):
        tid = p.get("id")
        if action == "task_add_minutes":
            rows = self._find(tid)
            if not rows:
                return {"ok": False, "error": "task not found"}
            if len(rows) > 1:
                return {"ok": False, "error": "duplicate id: " + tid + "（写しが次の回に下の行の番号を振り直します）"}
            if p.get("expect_name") and p["expect_name"] != rows[0]["name"]:
                return {"ok": False, "error": "name mismatch", "id": tid, "name": rows[0]["name"]}
            rows[0]["done_min"] += int(p["minutes"])
            return {"ok": True, "id": tid, "done_min": rows[0]["done_min"]}
        if action == "task_complete":
            rows = self._find(tid)
            if not rows:
                self.pending = [x for x in self.pending if x["id"] != tid]
                return ({"ok": True, "id": tid, "already": True} if any(d["id"] == tid for d in self.done)
                        else {"ok": False, "error": "task not found"})
            if p.get("expect_name") and p["expect_name"] != rows[0]["name"]:
                return {"ok": False, "error": "name mismatch", "id": tid, "name": rows[0]["name"]}
            self.tasks.remove(rows[0])
            self.pending = [x for x in self.pending if x["id"] != tid]
            self.done.append({"id": tid, "minutes": p.get("minutes"), "review": p.get("review", "")})
            return {"ok": True, "id": tid, "actual_min": p.get("minutes"), "calendar": "none"}
        if action == "task_pending_clear":
            n = len(self.pending)
            self.pending = [x for x in self.pending if x["id"] != tid]
            return {"ok": True, "id": tid, "removed": n != len(self.pending)}
        if action == "memo_add":
            self.memos.append(p["text"])
            return {"ok": True, "id": "M%03d" % len(self.memos)}
        if action == "sheet_cap_set":
            self.cap = int(p["minutes"])
            return {"ok": True, "cap_min": self.cap}
        return {"ok": False, "error": "unknown action"}

    def adds(self):
        """足した依頼（返事が ok だったもの）の数"""
        return sum(1 for r in self.reqs.values() if "done_min" in r)
