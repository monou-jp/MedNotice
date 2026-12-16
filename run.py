# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""MedNotice を起動する。

    python run.py                 # 既定 http://0.0.0.0:8080
    python run.py --port 8000
    python run.py --demo          # デモモード（ダミーデータ・定期リセット。データは data-demo/ に分離）

waitress がインストールされていればそれを使い（Windows でも動作）、
なければ Python 標準の wsgiref で起動する。
"""
import argparse
import os
import sys

parser = argparse.ArgumentParser(description="MedNotice 院内掲示・Web掲載事項管理システム")
parser.add_argument("--host", default=None)
parser.add_argument("--port", type=int, default=None)
parser.add_argument("--demo", action="store_true", help="デモモードで起動")
args = parser.parse_args()

if args.demo:
    os.environ["MEDNOTICE_DEMO"] = "1"

from mednotice import config  # noqa: E402

if args.demo:
    from mednotice.models import init_db, User  # noqa: E402
    init_db()
    if not User.select().exists():
        from mednotice import demo  # noqa: E402
        demo.reset()

from mednotice.app import application  # noqa: E402

host = args.host or config.HOST
port = args.port or config.PORT
print(f"MedNotice を起動しました: http://{'localhost' if host == '0.0.0.0' else host}:{port}{config.URL_PREFIX}/")
if config.DEMO_MODE:
    print("  デモモード: ログインID admin / パスワード demo-pass-2026 など（ログイン画面に表示）")
    print(f"  デモデータの保存先: {config.DATA_DIR}")
try:
    from waitress import serve
    serve(application, host=host, port=port, threads=8)
except ImportError:
    print("  （waitress が無いため wsgiref で起動します。本番運用では pip install waitress を推奨）", file=sys.stderr)
    from bottle import run
    run(application, host=host, port=port, quiet=True)
