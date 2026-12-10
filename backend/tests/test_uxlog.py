"""画面の操作の記録（UX ログ）のテスト。仕様（docs/UXLOG.md）を先に書いたもの。

- オフ（既定）のときは受けない・何も書かない。オンは本人が設定で切り替える（PC の中からだけ）
- スマホ（Tailscale 経由）からは受けない・設定も変えられない・分析も読めない
- 中身の形を確かめ、知らない項目（入力した文字など）は保存しない。private の押した記録には表示の文を残さない
- 1回の大きさ・1件の長さ・1日の量に上限。ファイル名は日付だけ（外からの文字を使わない）
- 古い日のファイルは KEEP_DAYS 日で消す
- 記録の置き場所（backend/data/uxlog）は git と公開（scripts/publish.py）に入らない
- 分析：熱の図の座標（画面の大きさの違いは割合にそろえる）、連打・何も起きない押し・エラーの順位、操作の流れ、
  「直すとよさそうな所」が根拠の数字つきで上から並ぶ
"""
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from app import config, crud
from app.services import uxlog, uxlog_analysis

REMOTE_HEADERS = {"host": "pc.tail1234.ts.net", "tailscale-user-login": "me@example.com"}
T0 = int(datetime(2026, 12, 3, 10, 0, 0).timestamp() * 1000)


@pytest.fixture(autouse=True)
def _uxdir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    uxlog.reset_memory()
    yield
    uxlog.reset_memory()


@pytest.fixture()
def on(db):
    crud.set_setting(db, uxlog.KEY_ENABLED, True)
    db.commit()
    return db


def click(**kw):
    ev = {"k": "click", "s": "home", "x": 100, "y": 50, "w": 1000, "h": 500,
          "tag": "button", "ux": "home.start", "cls": "button.hds-start"}
    ev.update(kw)
    return ev


def post(client, events, headers=None):
    events = [{"t": T0, **e} if isinstance(e, dict) else e for e in events]
    body = json.dumps({"v": 1, "sid": "abc12345", "events": events})
    return client.post("/api/ux/events", content=body, headers={"content-type": "text/plain", **(headers or {})})


def written(day="2026-12-03"):
    p = uxlog.log_dir() / f"{day}.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


# ---------- オン・オフ ----------
def test_off_by_default_rejects_and_writes_nothing(client, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    assert client.get("/api/ux/config").json()["enabled"] is False
    r = post(client, [click()])
    assert r.status_code == 409
    assert not uxlog.log_dir().exists() or list(uxlog.log_dir().iterdir()) == []


def test_turn_on_and_off_from_pc(client, db):
    assert client.put("/api/ux/config", json={"enabled": True}).json()["enabled"] is True
    assert crud.get_setting(db, uxlog.KEY_ENABLED) is True
    cfg = client.get("/api/ux/config").json()
    assert cfg["enabled"] is True and cfg["accepting"] is True
    assert client.put("/api/ux/config", json={"enabled": False}).json()["enabled"] is False


def test_only_true_counts_as_on(db):
    for v in ("yes", 1, "true", None):
        crud.set_setting(db, uxlog.KEY_ENABLED, v)
        assert uxlog.enabled(crud.get_setting(db, uxlog.KEY_ENABLED)) is False


def test_remote_cannot_send_change_or_read(client, on):
    assert post(client, [click()], headers=REMOTE_HEADERS).status_code == 403
    assert client.put("/api/ux/config", json={"enabled": False}, headers=REMOTE_HEADERS).status_code == 403
    assert client.get("/api/ux/report", headers=REMOTE_HEADERS).status_code == 403
    assert client.delete("/api/ux/events", headers=REMOTE_HEADERS).status_code == 403


def test_remote_config_says_not_accepting(client, on, monkeypatch):
    # 入口の remote_guard を通った本人の要求（スマホ）でも、記録は受けない
    from app import remote_access
    monkeypatch.setattr(remote_access, "load_config",
                        lambda: {"enabled": True, "host": "pc.tail1234.ts.net", "login": "me@example.com"})
    cfg = client.get("/api/ux/config", headers=REMOTE_HEADERS).json()
    assert cfg["accepting"] is False
    assert post(client, [click()], headers=REMOTE_HEADERS).status_code == 403


# ---------- 受け取り・取らないもの ----------
def test_writes_sanitized_events_to_dated_file(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    r = post(client, [click(value="打った文字", password="pw", amount=1200, extra={"a": 1}, txt="英語の長文")])
    assert r.status_code == 200 and r.json()["accepted"] == 1
    rows = written()
    assert len(rows) == 1
    row = rows[0]
    assert row["k"] == "click" and row["sid"] == "abc12345" and row["ux"] == "home.start"
    for k in ("value", "password", "amount", "extra", "txt"):
        assert k not in row
    assert "打った文字" not in json.dumps(row, ensure_ascii=False)
    assert "英語の長文" not in json.dumps(row, ensure_ascii=False)


def test_private_click_keeps_no_text(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    post(client, [click(priv=True, txt="12,000円 食費", s="money")])
    row = written()[0]
    assert row["priv"] is True and "txt" not in row
    assert row["x"] == 100 and row["tag"] == "button"


def test_field_clicks_keep_no_text(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    post(client, [click(tag="input", txt="secret"), click(tag="textarea", txt="メモ"), click(tag="select", txt="x")])
    assert all("txt" not in r for r in written())


@pytest.mark.parametrize("field,value", [
    ("txt", "ルーレット項目の名前"), ("ux", "やることの名前"), ("cls", "button.英語"), ("role", "歯医者"),
    ("aria", "習慣の名前"), ("title", "メモの中身"),
])
def test_user_written_text_never_reaches_the_file(client, on, at_time, field, value):
    """本人が書いた文（やること・習慣・ルーレット項目・予定・メモの名前）は、どの項目に入れて送られても保存しない
    （表示の文の項目は捨て、名前の項目 ux・cls・role は決まった文字の形だけ受ける）"""
    at_time(datetime(2026, 12, 3, 10, 0))
    post(client, [click(**{field: value})])
    assert value not in uxlog.log_dir().joinpath("2026-12-03.jsonl").read_text(encoding="utf-8")


def test_bad_events_are_dropped(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    bad = [
        {"k": "keydown", "t": T0, "s": "home", "key": "a"},     # 知らない種類（キー入力は取らない）
        click(s="../../etc"),                                   # 画面の名前の形が違う
        click(t="x"),                                           # 時刻が数でない
        "文字列",
        click(x=-5),                                            # 位置が範囲外
    ]
    r = post(client, bad + [click()])
    assert r.json()["accepted"] == 1 and r.json()["dropped"] == 5


def test_api_error_path_is_normalized(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    post(client, [{"k": "error", "t": T0, "s": "home", "kind": "api", "status": 423, "method": "DELETE",
                   "path": "/api/habits/英語の勉強?x=1"},
                  {"k": "error", "t": T0, "s": "home", "kind": "js", "msg": "TypeError: 予定の中身", "src": "a.js"}])
    rows = written()
    assert rows[0]["path"] == "/api/habits/:x" and rows[0]["status"] == 423
    assert "msg" not in rows[1] and "予定" not in json.dumps(rows, ensure_ascii=False)


def test_normalize_api_path():
    n = uxlog.normalize_api_path
    assert n("/api/life/events/12/done") == "/api/life/events/:x/done"
    assert n("http://127.0.0.1:5173/api/todo/today?date=2026-12-03") == "/api/todo/today"
    assert n("/api/background/My%20Pic.png") == "/api/background/:x"
    assert n("/bg/x.png") == ""
    assert n("/api/" + "a/" * 40).count("/") <= 13


# ---------- 上限 ----------
def test_body_too_large_is_413(client, on):
    big = [click(cls="a" * 60)] * 2000
    assert post(client, big).status_code == 413


def test_too_many_events_in_one_batch_are_cut(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    r = post(client, [click()] * (uxlog.MAX_EVENTS_PER_BATCH + 20))
    assert r.json()["accepted"] == uxlog.MAX_EVENTS_PER_BATCH


def test_moves_points_are_limited(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    pts = [[i, i] for i in range(uxlog.MAX_MOVE_POINTS + 50)] + [["a", 1], [5, -1]]
    post(client, [{"k": "moves", "t": T0, "s": "home", "w": 1000, "h": 500, "pts": pts}])
    assert len(written()[0]["pts"]) == uxlog.MAX_MOVE_POINTS


def test_daily_cap(client, on, at_time, monkeypatch):
    at_time(datetime(2026, 12, 3, 10, 0))
    monkeypatch.setattr(uxlog, "MAX_EVENTS_PER_DAY", 5)
    assert post(client, [click()] * 4).json()["accepted"] == 4
    r = post(client, [click()] * 4).json()
    assert r["accepted"] == 1 and r["full"] is True
    assert post(client, [click()]).json()["accepted"] == 0
    assert len(written()) == 5


def test_daily_cap_counts_existing_file_after_restart(client, on, at_time, monkeypatch):
    at_time(datetime(2026, 12, 3, 10, 0))
    monkeypatch.setattr(uxlog, "MAX_EVENTS_PER_DAY", 3)
    post(client, [click()] * 2)
    uxlog.reset_memory()   # 本体の再起動
    assert post(client, [click()] * 5).json()["accepted"] == 1


def test_file_name_comes_from_clock_only(client, on, at_time):
    at_time(datetime(2026, 12, 4, 9, 0))
    post(client, [click(s="home")])
    assert [p.name for p in uxlog.log_dir().iterdir()] == ["2026-12-04.jsonl"]


# ---------- 古い記録を消す・全部消す ----------
def test_prune_old_files(at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    d = uxlog.log_dir()
    d.mkdir(parents=True)
    for name in ("2026-10-01.jsonl", "2026-11-03.jsonl", "2026-11-04.jsonl", "2026-12-03.jsonl", "memo.txt"):
        (d / name).write_text("{}\n", encoding="utf-8")
    removed = uxlog.prune()
    assert sorted(removed) == ["2026-10-01.jsonl", "2026-11-03.jsonl"]
    assert sorted(p.name for p in d.iterdir()) == ["2026-11-04.jsonl", "2026-12-03.jsonl", "memo.txt"]


def test_delete_all(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    post(client, [click()])
    assert client.delete("/api/ux/events").json()["deleted"] == 1
    assert written() == []


# ---------- git・公開に入らない ----------
def test_log_dir_is_under_backend_data():
    assert uxlog.log_dir().parent == config.DATA_DIR


def test_uxlog_files_are_ignored_by_git():
    if shutil.which("git") is None:
        pytest.skip("git がありません")
    root = Path(__file__).resolve().parents[2]
    r = subprocess.run(["git", "check-ignore", "-q", "backend/data/uxlog/2026-12-03.jsonl"], cwd=root)
    assert r.returncode == 0


def test_uxlog_files_are_not_published(monkeypatch):
    import publish
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setattr(publish, "SRC", root)
    files = publish.public_files()
    assert not any(f.startswith("backend/data/") or f.endswith(".jsonl") for f in files)


# ---------- 分析 ----------
def test_heat_cell_uses_ratio_of_screen_size():
    assert uxlog_analysis.heat_cell(0, 0, 1000, 500, 10, 5) == (0, 0)
    assert uxlog_analysis.heat_cell(500, 250, 1000, 500, 10, 5) == (5, 2)
    # 画面の大きさが違っても、同じ割合の位置は同じ升目
    assert uxlog_analysis.heat_cell(1000, 400, 2000, 1000, 10, 5) == uxlog_analysis.heat_cell(500, 200, 1000, 500, 10, 5)
    assert uxlog_analysis.heat_cell(1000, 500, 1000, 500, 10, 5) == (9, 4)   # 右下の端は最後の升目
    assert uxlog_analysis.heat_cell(10, 10, 0, 500, 10, 5) is None
    assert uxlog_analysis.heat_cell(1200, 10, 1000, 500, 10, 5) is None


def test_heat_grid_counts_clicks_and_moves():
    evs = [click(x=10, y=10), click(x=10, y=10), click(x=990, y=490),
           {"k": "moves", "t": T0, "s": "home", "w": 1000, "h": 500, "pts": [[10, 10], [500, 250]]}]
    rep = uxlog_analysis.build_report(evs)
    heat = rep["heat"]["home"]
    cols, rows = heat["cols"], heat["rows"]
    assert sum(map(sum, heat["clicks"])) == 3 and sum(map(sum, heat["moves"])) == 2
    assert heat["clicks"][0][0] == 2 and heat["clicks"][rows - 1][cols - 1] == 1


def _seq(*evs, sid="s1"):
    out = []
    for i, e in enumerate(evs):
        e = dict(e)
        e.setdefault("t", T0 + i * 1000)
        e["sid"] = sid
        out.append(e)
    return out


def test_rage_dead_and_errors_are_ranked():
    evs = _seq(
        click(ux="home.start", rage=1, react=None), click(ux="home.start", rage=2, react=None), click(ux="home.start", rage=3, react=None),
        click(ux="home.start", rage=4, react=None),
        click(ux="home.title", tag="span", ia=False, dead=True), click(ux="home.title", tag="span", ia=False, dead=True),
        {"k": "error", "s": "home", "kind": "api", "status": 500, "method": "POST", "path": "/api/todo/check"},
    )
    rep = uxlog_analysis.build_report(evs)
    assert rep["problems"]["rage"][0]["el"] == "home.start" and rep["problems"]["rage"][0]["bursts"] == 1
    assert rep["problems"]["dead"][0]["el"] == "home.title" and rep["problems"]["dead"][0]["count"] == 2
    assert rep["problems"]["errors"][0]["path"] == "/api/todo/check"


def test_flow_counts_clicks_and_time_until_goal():
    evs = _seq(
        click(ux="a"), click(ux="b"), click(ux="c"),
        {"k": "goal", "s": "home", "name": "timer_start", "t": T0 + 6000},
        click(ux="d", t=T0 + 10000),
        {"k": "goal", "s": "home", "name": "timer_start", "t": T0 + 12000},
    )
    rep = uxlog_analysis.build_report(evs)
    f = next(x for x in rep["flows"] if x["goal"] == "timer_start")
    assert f["count"] == 2
    assert f["avg_clicks"] == 2.0          # 3 回と 1 回
    assert f["label"] == "タイマーを始める"


def test_back_and_forth_is_found():
    evs = _seq(
        {"k": "screen", "s": "more", "from": "home"},
        {"k": "screen", "s": "home", "from": "more"},
        {"k": "screen", "s": "more", "from": "home"},
        {"k": "screen", "s": "home", "from": "more"},
    )
    rep = uxlog_analysis.build_report(evs)
    assert rep["back_forth"][0]["count"] >= 2


def test_suggestions_have_numbers_and_are_sorted():
    evs = _seq(*[click(ux="home.start", react=2000) for _ in range(5)],
               *[click(ux="home.start", rage=r) for r in (1, 2, 3)],
               click(ux="home.close", react=100), click(ux="home.close", react=120), click(ux="home.close", react=110))
    rep = uxlog_analysis.build_report(evs)
    sug = rep["suggestions"]
    assert sug and sug[0]["el"] == "home.start"
    assert "ホーム" in sug[0]["text"] and "秒" in sug[0]["text"] and "連打" in sug[0]["text"]
    assert [s["score"] for s in sug] == sorted((s["score"] for s in sug), reverse=True)
    assert all(s["el"] != "home.close" for s in sug)   # 速く反応して困りごとのない所は出さない
    assert isinstance(uxlog_analysis.report_text(rep), str)


def test_private_click_label_uses_kind_only():
    evs = _seq(click(priv=True, s="money", cls="button.mny-row", ux=None))
    rep = uxlog_analysis.build_report([{k: v for k, v in e.items() if v is not None} for e in evs])
    el = rep["screens"][0]["top"][0]["el"]
    assert el == "button.mny-row"


def test_hours_are_counted():
    rep = uxlog_analysis.build_report(_seq(click()))
    assert rep["hours"][10] == 1 and sum(rep["hours"]) == 1


def test_report_endpoint(client, on, at_time):
    at_time(datetime(2026, 12, 3, 10, 0))
    post(client, [click(), click(ux="home.close")])
    rep = client.get("/api/ux/report?days=7").json()
    assert rep["totals"]["clicks"] == 2 and rep["period"]["to"] == "2026-12-03"
    assert client.get("/api/ux/report?days=0").status_code == 422


def test_report_tool_reads_files_and_prints_text_and_json(capsysbinary):
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "tools" / "uxlog_report.py"
    spec = importlib.util.spec_from_file_location("uxlog_report_tool", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    d = uxlog.log_dir()
    d.mkdir(parents=True)
    rows = [{**click(ux="home.start"), "t": T0, "sid": "s1", "rage": r} for r in (1, 2, 3)]
    (d / "2026-12-03.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + "壊れた行\n",
                                         encoding="utf-8")
    assert tool.main(["--from", "2026-12-01", "--to", "2026-12-03", "--both"]) == 0
    out = capsysbinary.readouterr().out.decode("utf-8")
    assert "直すとよさそうな所" in out and "連打 1 回" in out
    rep = json.loads(out[out.index("\n{") + 1:])
    assert rep["totals"]["clicks"] == 3 and rep["period"] == {"from": "2026-12-01", "to": "2026-12-03", "days": 3}


def test_heat_keeps_screen_shape():
    rep = uxlog_analysis.build_report([click(w=1720, h=640), click(w=1720, h=640), click(w=390, h=844, s="more")])
    assert rep["heat"]["home"]["aspect"] == round(1720 / 640, 3)
    assert rep["heat"]["more"]["aspect"] == round(390 / 844, 3)


def test_ux_names_are_read_in_japanese():
    assert uxlog_analysis.element_label({"ux": "home.timer-start"}) == "タイマーの開始"
    assert uxlog_analysis.element_label({"ux": "peek.home"}) == "タブ「ホーム」"
    assert uxlog_analysis.element_label({"ux": "more.uxlog"}) == "その他の面「操作の記録」"
    assert uxlog_analysis.element_label({"ux": "x.y", "cls": "div.a"}) == "x.y"
    assert uxlog_analysis.element_label({"cls": "div.a", "tag": "div"}) == "div.a"


def test_every_goal_of_the_screen_has_a_japanese_name():
    """画面（lib/uxlog.js の GOALS）の操作の完了の名前は、どれも分析の日本語の名前（GOAL_JA）がある"""
    import re
    from pathlib import Path

    from app.services import uxlog_analysis
    src = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "uxlog.js").read_text(encoding="utf-8")
    block = src.split("const GOALS = {", 1)[1].split("}", 1)[0]
    names = set(re.findall(r":\s*'([a-z_]+)'", block))
    assert {"sheet_complete", "fatigue_mark"} <= names
    assert names <= set(uxlog_analysis.GOAL_JA)
