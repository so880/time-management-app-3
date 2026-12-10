"""本体のログ（logs/backend.log）の行に時刻を付ける（2026-11-26 依頼者の希望：時刻は付けたい。行は減らさない・ファイルも回さない）。

本体は launcher が `python -m fastapi run` で起こし、出力（標準出力・標準エラー）を logs/backend.log に向けている。
fastapi run は uvicorn に自分のログの設定（fastapi_cli の get_uvicorn_log_config）を渡すので、起動の引数では形を変えられない。
そこで本体の起動時（main.lifespan の最初）に、uvicorn の公式の部品（uvicorn.logging の DefaultFormatter・AccessFormatter）で
形だけを時刻つきに替える。出す行・水準・出し先は変えない。
- uvicorn / uvicorn.error … "2026-11-26 17:21:47.123 INFO:     Application startup complete."
- uvicorn.access          … "2026-11-26 17:21:47.123 INFO:     127.0.0.1:52824 - "POST /api/widget/stop HTTP/1.1" 200 OK"
  （以前の形は端末の幅で2行に折り返していた。1つの要求を1行にして、findstr で探しやすくする）
- 本体自身の logging（logger.warning・logger.exception など）… "2026-11-26 17:21:47.123 WARNING app.services.autotimer: ..."
  以前は出し先が無く、Python の最後の手段（lastResort）が文だけを出していた。水準は今までどおり WARNING 以上
  （logging.basicConfig と同じ：根のロガーに出し先がすでにあれば何もしない。pytest の中では何も変えない）
時刻は PC の時計（本体の clock.now() と同じ時計）で、その行を作った時刻。形は clock.now_str と同じ "YYYY-MM-DD HH:MM:SS"＋ミリ秒
"""
import logging

from uvicorn.logging import AccessFormatter, ColourizedFormatter, DefaultFormatter

DATEFMT = "%Y-%m-%d %H:%M:%S"   # clock.now_str と同じ形
STAMP = "%(asctime)s.%(msecs)03d"
DEFAULT_FMT = STAMP + " %(levelprefix)s %(message)s"
ACCESS_FMT = STAMP + ' %(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s'
APP_FMT = STAMP + " %(levelname)s %(name)s: %(message)s"

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error")
ACCESS_LOGGER = "uvicorn.access"


def default_formatter() -> logging.Formatter:
    return DefaultFormatter(fmt=DEFAULT_FMT, datefmt=DATEFMT, use_colors=False)


def access_formatter() -> logging.Formatter:
    return AccessFormatter(fmt=ACCESS_FMT, datefmt=DATEFMT, use_colors=False)


def _uvicorn_handlers(name: str) -> list[logging.Handler]:
    """そのロガーの出し先のうち、uvicorn の設定で付いたもの（形が uvicorn の ColourizedFormatter の仲間。
    fastapi_cli の CustomFormatter もその子）。ほかの出し先（pytest の記録など）には触れない"""
    return [h for h in logging.getLogger(name).handlers if isinstance(h.formatter, ColourizedFormatter)]


def install() -> None:
    """uvicorn のロガーに付いている出し先の形を時刻つきに替え、本体のロガー（根）に時刻つきの出し先を用意する。
    main.lifespan の最初に呼ぶ（fastapi run はアプリを読み込んでから uvicorn のログを設定するので、読み込みの時点では
    まだ出し先が無い。そのため起動の最初の2行 "Started server process" "Waiting for application startup." には付かない）。
    根の出し先は logging.basicConfig で作る：すでに出し先があれば何もしない。何度呼んでも出し先は増えない"""
    for name in UVICORN_LOGGERS:
        for h in _uvicorn_handlers(name):
            h.setFormatter(default_formatter())
    for h in _uvicorn_handlers(ACCESS_LOGGER):
        h.setFormatter(access_formatter())
    logging.basicConfig(format=APP_FMT, datefmt=DATEFMT)
