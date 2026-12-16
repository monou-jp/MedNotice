# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""添付ファイルの保存。拡張子だけでなく先頭バイトで種類を確認する。"""
import hashlib
import secrets
from pathlib import Path

from . import config
from .models import FileAsset, today

ALLOWED = {
    "pdf": ("application/pdf", [b"%PDF"]),
    "png": ("image/png", [b"\x89PNG"]),
    "jpg": ("image/jpeg", [b"\xff\xd8\xff"]),
    "jpeg": ("image/jpeg", [b"\xff\xd8\xff"]),
    "gif": ("image/gif", [b"GIF8"]),
    "webp": ("image/webp", [b"RIFF"]),
}


class UploadError(ValueError):
    pass


def save_bytes(data: bytes, original_name: str, owner_type: str, owner_id: int, user=None,
               images_only=False):
    ext = Path(original_name).suffix.lower().lstrip(".")
    if ext not in ALLOWED:
        raise UploadError(f"対応していないファイル形式です（{original_name}）。PDF・PNG・JPEG・GIF・WebPのみ。")
    mime, magics = ALLOWED[ext]
    if images_only and not mime.startswith("image/"):
        raise UploadError("写真（画像ファイル）を選択してください。")
    if not any(data.startswith(m) for m in magics):
        raise UploadError(f"ファイルの中身が拡張子と一致しません（{original_name}）。")
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise UploadError(f"ファイルが大きすぎます（上限 {config.MAX_UPLOAD_MB}MB）。")
    sub = f"{today():%Y%m}"
    (config.UPLOAD_DIR / sub).mkdir(parents=True, exist_ok=True)
    stored = f"{sub}/{secrets.token_hex(16)}.{ext}"
    (config.UPLOAD_DIR / stored).write_bytes(data)
    safe_name = Path(original_name).name[:200]
    return FileAsset.create(
        owner_type=owner_type, owner_id=owner_id, original_name=safe_name, stored_name=stored,
        mime=mime, size=len(data), sha256=hashlib.sha256(data).hexdigest(), uploaded_by=user,
    )


def save_uploads(uploads, owner_type, owner_id, user=None, images_only=False):
    saved = []
    for up in uploads:
        if not up or not getattr(up, "raw_filename", ""):
            continue
        data = up.file.read()
        if not data:
            continue
        saved.append(save_bytes(data, up.raw_filename, owner_type, owner_id, user, images_only))
    return saved


def path_of(asset: FileAsset) -> Path:
    p = (config.UPLOAD_DIR / asset.stored_name).resolve()
    if config.UPLOAD_DIR.resolve() not in p.parents:
        raise UploadError("不正なパスです")
    return p


def delete_asset(asset: FileAsset):
    try:
        path_of(asset).unlink(missing_ok=True)
    except UploadError:
        pass
    asset.delete_instance()
