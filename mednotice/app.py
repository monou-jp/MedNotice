# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""アプリの組み立て。WSGI サーバからは `mednotice.app:application` を参照する。"""
from bottle import Bottle

from . import config
from .models import init_db
from .web import app
from . import routes_auth, routes_items, routes_places, routes_admin  # noqa: F401  ルート登録

init_db()

if config.URL_PREFIX:
    application = Bottle()
    application.mount(config.URL_PREFIX + "/", app)
else:
    application = app
