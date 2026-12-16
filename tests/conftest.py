# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""テスト共通設定。一時ディレクトリのDBを使い、手元の data/ には影響しない。"""
import os
import re
import sys
import tempfile

import pytest

_tmp = tempfile.mkdtemp(prefix="mednotice-test-")
os.environ["MEDNOTICE_DATA_DIR"] = _tmp
os.environ["MEDNOTICE_DEMO"] = "0"
os.environ["MEDNOTICE_COOKIE_SECURE"] = "0"
os.environ["MEDNOTICE_TRUST_PROXY"] = "0"
os.environ.pop("MEDNOTICE_URL_PREFIX", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import webtest  # noqa: E402
from mednotice.app import application  # noqa: E402
from mednotice import demo  # noqa: E402

PASSWORD = demo.DEMO_PASSWORD


@pytest.fixture()
def app():
    demo.reset()
    return webtest.TestApp(application, extra_environ={"REMOTE_ADDR": "127.0.0.1"})


@pytest.fixture()
def empty_app():
    """ユーザーが1人もいない状態（初期セットアップ前）。"""
    demo.wipe()
    return webtest.TestApp(application, extra_environ={"REMOTE_ADDR": "127.0.0.1"})


def csrf_of(res):
    m = re.search(r'name="_csrf" value="([^"]+)"', res.text)
    return m.group(1) if m else None


def login(app, username, password=PASSWORD, next_=""):
    app.reset()
    app.get("/login")
    res = app.post("/login", {"username": username, "password": password, "next": next_})
    assert res.status_int in (302, 303), res.text[:500]
    return res


def page_csrf(app, path="/"):
    return csrf_of(app.get(path))
