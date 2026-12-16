# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""起動時設定（環境変数で上書き可能）。

病院ごとの運用設定（病院名・リマインド日数・URL点検の可否など）は
DB の Setting テーブルに保存し、管理画面から変更する。
ここには「起動前に決まっていなければならない値」だけを置く。
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

_DEMO = os.environ.get("MEDNOTICE_DEMO", "0") == "1"

# デモモードでは、本番データを誤って消さないよう既定の保存先を data-demo/ に分ける
DATA_DIR = Path(os.environ.get("MEDNOTICE_DATA_DIR", BASE_DIR / ("data-demo" if _DEMO else "data")))
DB_PATH = Path(os.environ.get("MEDNOTICE_DB", DATA_DIR / "mednotice.sqlite3"))
UPLOAD_DIR = Path(os.environ.get("MEDNOTICE_UPLOAD_DIR", DATA_DIR / "uploads"))
BACKUP_DIR = Path(os.environ.get("MEDNOTICE_BACKUP_DIR", DATA_DIR / "backups"))
EXPORT_DIR = Path(os.environ.get("MEDNOTICE_EXPORT_DIR", DATA_DIR / "exports"))

HOST = os.environ.get("MEDNOTICE_HOST", "0.0.0.0")
PORT = int(os.environ.get("MEDNOTICE_PORT", "8080"))

# URL のサブパスで公開する場合（例: /mednotice）。リバースプロキシ配下向け
URL_PREFIX = os.environ.get("MEDNOTICE_URL_PREFIX", "").rstrip("/")

# デモモード：画面上部に表示、ログイン画面にデモアカウントを表示、
# DEMO_RESET_HOURS 経過ごとにアクセス時に自動でダミーデータへ戻す（0 で無効）
DEMO_MODE = _DEMO
DEMO_RESET_HOURS = float(os.environ.get("MEDNOTICE_DEMO_RESET_HOURS", "6"))

# リバースプロキシ（IIS / nginx / Apache）配下で動かす場合のみ 1。
# 1 のときだけ X-Forwarded-For ヘッダーを信頼して操作ログの IP アドレスに使う。
# 直接アクセスできる環境で 1 にすると、IP アドレスを偽装されるので注意。
TRUST_PROXY = os.environ.get("MEDNOTICE_TRUST_PROXY", "0") == "1"

# AGPL 第3版第13条への対応：画面フッターに表示するソースコードの入手先。
# ソースコードを改変して運用する場合は、改変後のソースの入手先に変更すること。
SOURCE_URL = os.environ.get("MEDNOTICE_SOURCE_URL", "https://github.com/monou-jp/MedNotice")

# Cookie に Secure 属性を付けるか（HTTPS 運用時は 1）
COOKIE_SECURE = os.environ.get("MEDNOTICE_COOKIE_SECURE", "0") == "1"
SESSION_HOURS = float(os.environ.get("MEDNOTICE_SESSION_HOURS", "10"))

# アップロード上限（MB）
MAX_UPLOAD_MB = int(os.environ.get("MEDNOTICE_MAX_UPLOAD_MB", "20"))

# 掲示PDFに埋め込む日本語フォント（TrueType の .ttf / .ttc のパス）。
# 未指定時は fonts/ や OS のフォントを自動で探し、見つからなければ
# ReportLab 内蔵の CID フォント（HeiseiKakuGo-W5、埋め込みなし）を使う。
PDF_FONT_PATH = os.environ.get("MEDNOTICE_PDF_FONT", "")

LOGIN_MAX_FAILS = 5
LOGIN_LOCK_MINUTES = 15

for d in (DATA_DIR, UPLOAD_DIR, BACKUP_DIR, EXPORT_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Apache（CGI・レンタルサーバ）で data/ が公開ディレクトリ内に置かれた場合の保険。
# mod_rewrite が無効でも DB・添付・バックアップを直接ダウンロードされないようにする。
_HTACCESS = DATA_DIR / ".htaccess"
_HTACCESS_BODY = """# MedNotice: このフォルダ（DB・添付・バックアップ）は Web から参照させない
<IfModule mod_authz_core.c>
    Require all denied
</IfModule>
<IfModule !mod_authz_core.c>
    Order allow,deny
    Deny from all
</IfModule>
"""
if not _HTACCESS.exists():
    try:
        _HTACCESS.write_text(_HTACCESS_BODY, encoding="utf-8")
    except OSError:
        pass
