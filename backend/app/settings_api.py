"""設定（settings）と背景画像の API。

- 設定の変更は gate_api.check_settings_change を必ず通す（制限中は弱める変更を 423 で拒否）
- 秘密の設定（API キー・パスワード・合言葉）は画面に返さず、空で送られたら変更しない
"""
import logging
import re
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from . import clock, crud, gate_api, remote_access, widget_sessions
from .secret_keys import PRIVATE_SETTING_KEYS, SECRET_SETTING_KEYS
from .database import get_db
from .services import gate

router = APIRouter()
logger = logging.getLogger(__name__)

# アップロード背景画像の保存先（/bg/ファイル名 で配信。main.py が mount する）
BG_DIR = Path(__file__).resolve().parent.parent / "bg_images"
BG_MAX_BYTES = 10 * 1024 * 1024   # 背景画像の大きさの上限（10MB）
# ファイルの先頭の数バイト（画像の種類の印）。拡張子だけでは中身を確かめられないため
IMAGE_SIGNATURES = {"png": (b"\x89PNG\r\n\x1a\n",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",)}

# 画面には中身を返さない設定（API キー・パスワード・合言葉。キーの一覧は secret_keys.py だけに書く）。
# 画面には「設定済みかどうか」だけを secrets_set で返し、保存は「新しい値を入力したときだけ」上書きする
# （空のまま送られたら変更しない）


def _settings_for_screen(settings: dict, remote: bool = False) -> dict:
    """画面に返す設定。remote（スマホから Tailscale 経由）のときは、公開してはいけない値
    （PRIVATE_SETTING_KEYS：メールアドレス・Apps Script の URL など）と、スマホの接続の設定も空にする"""
    out = dict(settings)
    if remote:
        for k in (*PRIVATE_SETTING_KEYS, *remote_access.REMOTE_SETTING_KEYS):
            if k in out:
                out[k] = ""
    out.pop(widget_sessions.SETTING_KEY, None)   # 本体の内部の記録（画面では使わない。小窓の ping ごとに変わる）
    out["secrets_set"] = {k: bool(str(settings.get(k) or "").strip()) for k in SECRET_SETTING_KEYS}
    for k in SECRET_SETTING_KEYS:
        if k in out:
            out[k] = ""
    return out


@router.get("/api/settings")
def read_settings(db: Session = Depends(get_db), request: Request = None):
    remote = request is not None and remote_access.request_is_remote(request)
    return _settings_for_screen(crud.get_all_settings(db), remote=remote)


@router.put("/api/settings")
def update_settings(changes: dict[str, object] = Body(...), db: Session = Depends(get_db)):
    """設定の更新（渡されたキーだけ上書き）。キーは文字列、値は JSON の値（設定は key/JSON の表）"""
    changes = dict(changes)
    changes.pop("secrets_set", None)   # 画面向けの表示用の項目は保存しない
    for k in SECRET_SETTING_KEYS:      # 秘密の項目は空なら「変更しない」
        if k in changes and not str(changes[k] or "").strip():
            changes.pop(k)
    gate_api.check_settings_change(db, changes)  # 制限中はブロック設定を弱められない（423）
    gate_api.stamp_switches(changes)             # 制限のオフはその日だけ有効
    for key, value in changes.items():
        crud.set_setting(db, key, value)
    gate.publish_gate(db)   # 制限のオン／オフ・キーワードの変更をワーカーへすぐ渡す
    db.commit()
    return _settings_for_screen(crud.get_all_settings(db))


# ---------- 背景画像 ----------
def _check_image(data: bytes, ext: str) -> None:
    """大きさ（413）と、中身が本当にその種類の画像か（422）を確かめる"""
    if len(data) > BG_MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"画像は {BG_MAX_BYTES // (1024 * 1024)}MB までです")
    if not data.startswith(IMAGE_SIGNATURES[ext]):
        raise HTTPException(status_code=422, detail="画像ファイル（png / jpg）として読めません")


@router.post("/api/background/upload")
def upload_background(file: UploadFile, db: Session = Depends(get_db)):
    """背景画像のアップロード（png / jpg。10MB まで。中身の先頭を見て画像か確かめる）"""
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in IMAGE_SIGNATURES:
        raise HTTPException(status_code=422, detail="png / jpg / jpeg のみ対応です")
    data = file.file.read(BG_MAX_BYTES + 1)
    _check_image(data, ext)
    safe = re.sub(r"[^A-Za-z0-9._-]", "", file.filename or "bg")
    fname = clock.now().strftime("%Y%m%d_%H%M%S_") + safe
    if not fname.lower().endswith("." + ext):
        fname = fname + "." + ext
    BG_DIR.mkdir(parents=True, exist_ok=True)
    (BG_DIR / fname).write_bytes(data)
    hist = crud.get_setting(db, "bg_history") or []
    if fname not in hist:
        hist.insert(0, fname)
    crud.set_setting(db, "bg_history", hist)
    crud.set_setting(db, "bg_current_file", fname)
    db.commit()
    return {"filename": fname, "url": f"/bg/{fname}"}


@router.delete("/api/background/{fname}")
def delete_background(fname: str, db: Session = Depends(get_db)):
    """背景画像を履歴から削除（ファイルも削除）"""
    hist = [h for h in (crud.get_setting(db, "bg_history") or []) if h != fname]
    crud.set_setting(db, "bg_history", hist)
    if crud.get_setting(db, "bg_current_file") == fname:
        crud.set_setting(db, "bg_current_file", hist[0] if hist else "")
    db.commit()
    try:
        (BG_DIR / Path(fname).name).unlink(missing_ok=True)
    except OSError:
        logger.exception("背景画像 %s を消せません（履歴からは外しました）", fname)
    return {"ok": True, "bg_history": hist}
