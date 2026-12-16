#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""MedNotice CGI 起動スクリプト（レンタルサーバ・Apache の CGI 環境向け）

環境変数は .htaccess の SetEnv で指定できます（例: SetEnv MEDNOTICE_DEMO 1）。
公開デモサイトとして使う場合のみ MEDNOTICE_DEMO=1 にしてください。
デモモードでは一定時間ごとに全データがダミーデータで上書きされます。
"""
import os
import sys

# アプリのルートディレクトリを検索パスに追加
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
# pip install -t lib でパッケージを入れた場合（レンタルサーバ等）
_LIB = os.path.join(BASE_DIR, "lib")
if os.path.isdir(_LIB) and _LIB not in sys.path:
    sys.path.insert(1, _LIB)

from mednotice import config  # noqa: E402
from mednotice.models import init_db, User  # noqa: E402

init_db()
if config.DEMO_MODE and not User.select().exists():
    from mednotice import demo  # noqa: E402
    demo.reset()

from mednotice.app import application  # noqa: E402
import bottle  # noqa: E402

bottle.run(app=application, server="cgi", quiet=True)
