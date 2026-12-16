# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""バックアップと復元。

バックアップZIPの中身:
  manifest.json      作成日時・アプリ版・件数
  mednotice.sqlite3  SQLite のオンラインバックアップ（稼働中でも整合性のとれた複製）
  uploads/...        添付ファイル一式
"""
import datetime as dt
import io
import json
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from . import config, __version__
from .models import db, Item, AuditLog, Session, init_db

DB_ENTRY = "mednotice.sqlite3"


def _sqlite_copy(dest: Path):
    src = sqlite3.connect(str(config.DB_PATH))
    dst = sqlite3.connect(str(dest))
    with dst:
        src.backup(dst)
    dst.close()
    src.close()


def create_backup_bytes():
    with tempfile.TemporaryDirectory() as td:
        tmpdb = Path(td) / DB_ENTRY
        _sqlite_copy(tmpdb)
        # ログイン中のセッショントークンはバックアップに含めない（ZIP流出時の乗っ取り防止）
        con = sqlite3.connect(str(tmpdb))
        with con:
            con.execute(f"DELETE FROM {Session._meta.table_name}")
        con.execute("VACUUM")
        con.close()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            manifest = {
                "app": "MedNotice", "version": __version__,
                "created_at": dt.datetime.now().isoformat(timespec="seconds"),
                "items": Item.select().count(),
            }
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            z.write(tmpdb, DB_ENTRY)
            for p in config.UPLOAD_DIR.rglob("*"):
                if p.is_file():
                    z.write(p, "uploads/" + p.relative_to(config.UPLOAD_DIR).as_posix())
        return buf.getvalue()


def create_backup_file(keep=30):
    data = create_backup_bytes()
    name = f"mednotice-backup-{dt.datetime.now():%Y%m%d-%H%M%S}.zip"
    path = config.BACKUP_DIR / name
    path.write_bytes(data)
    files = sorted(config.BACKUP_DIR.glob("mednotice-backup-*.zip"))
    for old in files[:-keep] if keep and len(files) > keep else []:
        old.unlink(missing_ok=True)
    return path


def list_backups():
    return sorted(config.BACKUP_DIR.glob("mednotice-backup-*.zip"), reverse=True)


def restore_backup_bytes(data: bytes):
    """復元前に現状を自動バックアップしてから置き換える。"""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if "manifest.json" not in names or DB_ENTRY not in names:
            raise ValueError("MedNotice のバックアップファイルではありません。")
        manifest = json.loads(z.read("manifest.json"))
        if manifest.get("app") != "MedNotice":
            raise ValueError("MedNotice のバックアップファイルではありません。")
        for n in names:
            if n.startswith("/") or ".." in Path(n).parts:
                raise ValueError("不正なパスを含むファイルです。")
        safety = create_backup_file(keep=0)
        with tempfile.TemporaryDirectory() as td:
            z.extractall(td)
            # 簡易検査
            con = sqlite3.connect(str(Path(td) / DB_ENTRY))
            ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            con.close()
            if ok != "ok":
                raise ValueError("バックアップ内のデータベースが破損しています。")
            db.close()
            for suffix in ("", "-wal", "-shm"):
                Path(str(config.DB_PATH) + suffix).unlink(missing_ok=True)
            shutil.copy2(Path(td) / DB_ENTRY, config.DB_PATH)
            if config.UPLOAD_DIR.exists():
                shutil.rmtree(config.UPLOAD_DIR)
            src_up = Path(td) / "uploads"
            if src_up.exists():
                shutil.copytree(src_up, config.UPLOAD_DIR)
            else:
                config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            init_db()  # 古い版のバックアップでも、足りない列を追加して使えるようにする
            Session.delete().execute()  # 復元後は全員ログインし直し
    AuditLog.create(action="restore", target_type="system",
                    summary=f"バックアップから復元（{manifest.get('created_at')}作成）。"
                            f"復元前の状態は {safety.name} に保存")
    return manifest, safety
