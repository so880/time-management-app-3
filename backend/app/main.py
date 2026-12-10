"""FastAPI 入口：アプリの組み立て（起動時の処理・ミドルウェア・各機能の API のまとめ）だけを置く。

起動: launcher.py が backend フォルダで `python -m fastapi run app/main.py --host 127.0.0.1 --port <空き番号>`
  （自動再読み込みなし。番号は backend/data/runtime.json。自動ドキュメントは /docs）
  **本体は1つのプロセスで動かす前提**（--workers を付けない）。小窓の状態（widget_api）・計測区間（widget_sessions）・
  在席の記録とカメラの状態（presence_api）・解除の申請の順番待ち（gate_api）はプロセスのメモリとロックで守っている。
  複数のプロセスにすると、同じ区間を二重に数える・申請の上限を超えるなどが起きる

機能ごとの API:
  focus_api（今日の状態・履歴・ルーレット・集中モード）／ widget_api（小窓）／ settings_api（設定・背景画像）／
  gate_api（解放判定・緊急解除）／ exemption_api（面接などの特例）／ todo_api（やること）／ life_api（ライフ）／
  presence_api（在席）／ money_api・mail_import・gcal_sync・jobs_api・notion_sync
状態コードの決まりは schemas.py の先頭。
"""
import logging
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (activity_api, applog, autotimer_api, config, crud, exemption_api, fatigue_api, focus_api, gas_admin_api,
               gate_api, gcal_sync, jobs_api, life_api, life_assignments, local_backup, loops, mail_import, migrate, models,
               money_api, notion_sync, policy, policy_api, presence_api, remote_access, remote_api, settings_api, sheet_api,
               sheet_sync, tab_api, todo_api, uxlog_api, widget_api, worker_secret)
from .database import SessionLocal, engine
from .services import gate

logger = logging.getLogger(__name__)

# この本体に接続してよいホスト名（本人の PC の中だけ。スマホからの Tailscale の名前は remote_access が確かめる）
LOCAL_HOSTS = remote_access.LOCAL_HOSTS


def _startup_data() -> None:
    """起動時の DB の準備（構造の更新・初期データ・今日の状態の行）。GET の API が DB に書かなくて済むように、
    作るべきものはここと書く API で作る"""
    models.Base.metadata.create_all(bind=engine)
    migrate.ensure_new_columns(engine)  # 2026-11 までの列追加（凍結。新しい変更は migrate.upgrade に版を足す）
    migrate.upgrade(engine)             # 構造の変更（版ごとに1回だけ。実行前に複製を取る）
    with SessionLocal() as db:
        migrate.seed_settings(db)             # 新しい DB の初期設定
        money_api.ensure_money_defaults(db)   # マネー設定の初期化
        mail_import.ensure_mail_defaults(db)  # メール取り込み設定の初期化
        gate.ensure_gate_defaults(db)     # サイト制限の初期化
        todo_api.ensure_todo_migration(db)    # やること（todo_items）の初期データ（新しいDBのみ）
        db.commit()
        migrate.cleanup_legacy_todo(db, engine)  # 旧 habit_checks・旧キーの後始末（残骸があるときだけ）
        migrate.migrate_roulette_items(db)    # 通常勉強／重点 → ルーレット項目（assignments）へ（1回だけ）
        crud.get_or_create_state(db)          # 今日の状態の行（日付が変わっていれば今日の初期値に）
        life_assignments.ensure_recurring_instances(db)   # 毎週の課題の今週分
        gate.publish_gate(db)             # 解放判定（gate_today）をすぐ書く（ワーカーはこの結果を読む）
        db.commit()
    worker_secret.ensure_new()   # 📷 webcam_worker の合言葉（起動のたびに作り直す。在席のサンプルの受け取りで確かめる）


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """起動時の初期化（FastAPI公式の lifespan 方式）"""
    applog.install()   # logs/backend.log の行に時刻を付ける（行・水準・出し先は変えない）
    _startup_data()
    # 裏で動く処理（デーモンなので終了処理は不要）
    threading.Thread(target=mail_import.poll_loop, daemon=True).start()   # 利用通知メールの自動チェック（有効時のみ）
    threading.Thread(target=gcal_sync.poll_loop, daemon=True).start()     # Googleカレンダー同期・メインカレンダーの読み取り
    # iPhone のタイマー・受け取り箱を約30秒ごとに取り込む。PC の計測状態（スマホ用ページに見せる）と
    # スマホからの「PC の計測を止める」は小窓の API（widget_api）のものを渡す
    threading.Thread(target=gcal_sync.phone_poll_loop, args=(widget_api.pc_timer_state, widget_api.pc_timer_stop),
                     daemon=True).start()
    # Notion の取り込み・書き戻しは止めた（2026-12-03 依頼者の決定 6。シートが唯一の正。データは消さずに残す）
    # シート（Google スプレッドシート）の写しを読む・送信待ちを送る（起動の20秒後から30秒ごと。sheet_sync）
    threading.Thread(target=sheet_sync.loop, daemon=True).start()
    threading.Thread(target=local_backup.backup_loop, daemon=True).start()    # ローカル日次バックアップ（7世代）
    gate_api.start_refresh_thread()   # 解放判定（gate_today）を60秒ごとに書き直す（ワーカーはこの結果を読む）
    # ⏱ 自動のタイマー：カメラと PC の様子から、約5秒ごとに始める・止めるを判断する（小窓へは /api/widget/command で伝える）
    threading.Thread(target=loops.run_forever, args=(15, policy.AUTOTIMER_TICK_SEC, widget_api.autotimer_tick),
                     kwargs={"name": "自動のタイマー"}, daemon=True).start()
    yield


app = FastAPI(title="Focus & Cafe Roulette API", lifespan=lifespan)

# 画面（Vite）は自分の proxy（frontend/vite.config.js）で /api /bg をここへ中継するので、
# ブラウザから見ると同じオリジン。CORS の許可は置かない（他のサイトから API を読ませないため。2026-11-06）

@app.middleware("http")
async def remote_guard(request: Request, call_next):
    """スマホ・iPad から Tailscale 経由で来た要求（remote_access.is_remote）は、許可した本人のアカウントで、
    遠くから使える操作だけを通す（remote_access.check）。PC の中からの要求は今までどおり。
    下の TrustedHostMiddleware の内側で動く（知らないホスト名は先に 400 になる）"""
    bad = remote_access.check(request.method, request.url.path, request.headers.get("host", ""), request.headers)
    if bad is not None:
        return JSONResponse(status_code=bad[0], content={"detail": bad[1]})
    return await call_next(request)


# 宛先のホスト名は 127.0.0.1 / localhost と Tailscale の名前（*.ts.net）だけ受け付ける（Starlette 公式の TrustedHostMiddleware）。
# 悪意のあるサイトが自分のドメイン名を 127.0.0.1 に向け直して（DNS リバインディング）API を読むのを防ぐ。
# *.ts.net は「設定した PC の名前と同じか」「本人のアカウントか」を remote_guard がさらに確かめる
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*LOCAL_HOSTS, "*.ts.net"])


ORIGINS_TTL_SEC = 5   # 許可するオリジンを読み直す間隔（runtime.json の番号が変わったときに追いつく）
_origins_cache: dict = {"at": -1e9, "set": frozenset()}


def _origin_key(origin: str) -> str:
    """Origin を "scheme://host:port" にそろえる（番号が省略されていれば scheme の既定）。読めなければ空"""
    try:
        u = urlsplit(origin.strip())
        port = u.port or {"http": 80, "https": 443}.get(u.scheme)
    except ValueError:
        return ""
    if not u.scheme or not u.hostname or port is None:
        return ""
    return f"{u.scheme.lower()}://{u.hostname.lower()}:{port}"


def allowed_origins() -> frozenset[str]:
    """書き込みを受け付ける Origin：画面（Vite）と本体そのもの（/docs）の、今の番号（appctl.frontend_url と同じ番号）。
    ホスト名は 127.0.0.1 / localhost、scheme は http だけ。
    スマホからの接続をオンにしていれば、PC の Tailscale の名前（https://<remote_host>）も（remote_access.remote_origin）"""
    now = time.monotonic()
    if now - _origins_cache["at"] > ORIGINS_TTL_SEC:
        ctl = config.appctl()
        ports = {ctl.frontend_port(), ctl.backend_port()}
        _origins_cache.update({"at": now, "set": frozenset(f"http://{h}:{p}" for h in LOCAL_HOSTS for p in ports)})
    remote = remote_access.remote_origin()
    return _origins_cache["set"] | {remote} if remote else _origins_cache["set"]


@app.middleware("http")
async def reject_cross_site_writes(request: Request, call_next):
    """他のサイトから送られた書き込み（CSRF）を拒否する。
    ブラウザは別のサイトからの POST などに Origin ヘッダーを付けるので、それが画面のオリジン
    （scheme・ホスト名・番号まで一致）でなければ 403。同じ PC の別のアプリ（別の番号）のページからも受け付けない。
    Origin の無い要求（小窓・ワーカー・ツール）はそのまま通す"""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin is not None and _origin_key(origin) not in allowed_origins():
            return JSONResponse(status_code=403, content={"detail": "このサイトからの操作は受け付けません"})
    return await call_next(request)


@app.middleware("http")
async def webcam_same_origin_only(request: Request, call_next):
    """カメラの映り方の確認の画像（/api/presence/preview/）は、
    この画面からの読み込み・直接開いたときだけ返す。
    ほかのサイトのページに埋め込まれた読み込み（ブラウザが Sec-Fetch-Site: cross-site / same-site を付ける）は 403。
    この見出しを付けない読み込み（ツールなど）はそのまま通す"""
    if request.url.path.startswith("/api/presence/preview/"):
        site = request.headers.get("sec-fetch-site")
        if site is not None and site not in ("same-origin", "none"):
            return JSONResponse(status_code=403, content={"detail": "このサイトからは読めません"})
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    """入力の確認（Pydantic）の失敗は 422 のまま、detail を画面にそのまま出せる日本語の1文にする
    （画面は detail が文字列ならそれを表示する：frontend/src/api.js）"""
    parts = []
    for e in exc.errors()[:3]:
        where = ".".join(str(x) for x in e.get("loc", ())[1:]) or "入力"
        msg = str(e.get("msg", "")).removeprefix("Value error, ")
        parts.append(f"{where}：{msg}")
    return JSONResponse(status_code=422, content={"detail": "入力の形式が正しくありません（" + "／".join(parts) + "）"})


# アップロードした背景画像を配信（/bg/ファイル名）
settings_api.BG_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/bg", StaticFiles(directory=str(settings_api.BG_DIR)), name="bg")

for _router in (
    focus_api.router,       # 今日の状態・履歴・ルーレット・集中モード・ふりかえり
    widget_api.router,      # 小窓（生存確認・開始／停止の指示）
    settings_api.router,    # 設定・背景画像
    life_api.router,        # ライフ（時間割・予定・ルーレット項目・カレンダー・集計）
    money_api.router,       # 金銭管理
    mail_import.router,     # 利用通知メールの自動取り込み
    gcal_sync.router,       # Google連携（カレンダー同期・iPhone記録取り込み）
    gas_admin_api.router,   # Apps Script の管理（PC の合言葉の入れ替え・シートの準備。PC の中からだけ）
    jobs_api.router,        # 就活
    gate_api.router,        # 🔒 解放判定・緊急解除
    todo_api.router,        # 📋 やること（must / habit / periodic）
    presence_api.router,    # 📷 Webカメラ在席判定（F22）
    activity_api.router,    # 📷 勉強ではない状態の判定（スマホ・深くもたれた姿勢）
    autotimer_api.router,   # ⏱ 自動のタイマー（保留への答え・オンオフ・PC の様子）
    notion_sync.router,     # Notion 連携（取り込みは止めた。設定画面の状態の表示・手の取り込みの口だけ残す）
    fatigue_api.router,     # 😮‍💨 疲れた の記録の一覧・集計・取り消し（2026-12-03）
    sheet_api.router,       # シート（Google スプレッドシート）のやること・完了・思考メモ（2026-12-03）
    exemption_api.router,   # 💼 面接などの特例（AI 審査）
    policy_api.router,      # 画面が使う決まった値（読むだけ）
    remote_api.router,      # スマホ・iPad（Tailscale 経由）のホームと、その接続の設定
    tab_api.router,         # アプリのタブが開いているか（起動のときに新しいタブを開くかの判断。launcher.py）
    uxlog_api.router,       # 画面の操作の記録（UX ログ。既定はオフ・PC の中からだけ。docs/UXLOG.md）
):
    app.include_router(_router)


@app.get("/api/health")
def health_check():
    # app：起動役（appctl.backend_alive）が「他のアプリの同じ番号」と区別するための名前
    return {"status": "ok", "app": "focus-cafe"}
