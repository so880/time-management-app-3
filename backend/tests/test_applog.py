"""本体のログの行に時刻を付ける（app/applog.py）"""
import io
import logging
import re
from datetime import datetime

import pytest
from fastapi_cli.utils.cli import CustomFormatter

from app import applog

STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\.\d{3} ")


@pytest.fixture()
def uvicorn_handlers():
    """fastapi run と同じように、uvicorn のロガーに出し先を付けておく（テストのあとで外す）"""
    out = {}
    added = []
    for name in ("uvicorn", "uvicorn.access"):
        buf = io.StringIO()
        h = logging.StreamHandler(buf)
        h.setFormatter(CustomFormatter(fmt="%(levelprefix)s %(message)s"))   # fastapi run が付ける形（時刻なし）
        lg = logging.getLogger(name)
        lg.addHandler(h)
        added.append((lg, h, lg.level, lg.propagate))
        lg.setLevel(logging.INFO)
        lg.propagate = False   # fastapi run の設定と同じ（uvicorn・uvicorn.access は上へ渡さない）
        out[name] = buf
    yield out
    for lg, h, level, prop in added:
        lg.removeHandler(h)
        lg.setLevel(level)
        lg.propagate = prop


def _stamp_ok(line: str) -> None:
    m = STAMP_RE.match(line)
    assert m, line
    t = datetime.strptime(m.group(1), applog.DATEFMT)
    assert abs((datetime.now() - t).total_seconds()) < 5   # PC の時計（clock.now() と同じ時計）の、いまの時刻


def test_uvicorn_lines_get_a_timestamp_and_stay_one_line(uvicorn_handlers):
    applog.install()
    logging.getLogger("uvicorn.error").info("Application startup complete.")
    logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:52824", "POST",
                                             "/api/widget/stop", "1.1", 200)
    err = uvicorn_handlers["uvicorn"].getvalue().splitlines()
    acc = uvicorn_handlers["uvicorn.access"].getvalue().splitlines()
    assert len(err) == 1 and len(acc) == 1   # 行は減らさず、折り返さない
    _stamp_ok(err[0])
    _stamp_ok(acc[0])
    assert err[0].endswith("INFO:     Application startup complete.")
    assert acc[0].endswith('INFO:     127.0.0.1:52824 - "POST /api/widget/stop HTTP/1.1" 200 OK')   # uvicorn の標準の形


def test_install_twice_does_not_add_handlers(uvicorn_handlers):
    root = logging.getLogger()
    before = list(root.handlers)
    applog.install()
    applog.install()
    assert root.handlers == before            # pytest の中（根に出し先がある）では何も足さない
    access = [h for h in logging.getLogger("uvicorn.access").handlers if isinstance(h, logging.StreamHandler)
              and getattr(h, "stream", None) is uvicorn_handlers["uvicorn.access"]]
    assert len(access) == 1 and STAMP_RE.match(access[0].format(logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", "/api/health", "1.1", 200), None)))


def test_app_warning_format_has_time_level_and_name():
    rec = logging.LogRecord("app.services.autotimer", logging.WARNING, __file__, 1, "自動のタイマー %s", ("x",), None)
    line = logging.Formatter(applog.APP_FMT, applog.DATEFMT).format(rec)
    _stamp_ok(line)
    assert line.endswith("WARNING app.services.autotimer: 自動のタイマー x")
