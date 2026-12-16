# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""セキュリティ上の確認（権限・CSRF・XSS・オープンリダイレクト・API）。"""
import io
import zipfile

import pytest

from conftest import login, page_csrf
from mednotice import config
from mednotice.models import Item, ItemVersion, WebTarget, Setting, AuditLog, Session, User


def test_csrf_required(app):
    login(app, "admin")
    it = Item.select().first()
    res = app.post(f"/items/{it.id}/reviewed", {"comment": "x"}, status=403)
    assert res.status_int == 403


def test_role_enforced(app):
    login(app, "etsuran")
    csrf = page_csrf(app)
    it = Item.select().first()
    app.get("/admin/settings", status=403)
    app.get("/items/new", status=403)
    app.post(f"/items/{it.id}/retire", {"_csrf": csrf}, status=403)
    app.get("/admin/csv/export/users", status=403)


def test_poster_cannot_complete_web_tasks(app):
    from mednotice.models import Task
    login(app, "kango")
    csrf = page_csrf(app)
    t = Task.select().where((Task.kind == "web") & (Task.status == "open")).first()
    if t is None:
        pytest.skip("デモにWeb作業がない")
    res = app.post(f"/tasks/{t.id}/done", {"_csrf": csrf, "back": "/tasks"})
    assert Task.get_by_id(t.id).status == "open"
    assert res.status_int == 302


@pytest.mark.parametrize("nxt", ["//evil.example/", "/\\evil.example/", "https://evil.example/", "/\t/evil"])
def test_login_open_redirect(app, nxt):
    res = login(app, "admin", next_=nxt)
    assert "evil" not in res.location


def test_login_next_ok(app):
    res = login(app, "admin", next_="/items?cat=x")
    assert res.location.endswith("/items?cat=x")


def test_login_lockout(app):
    app.get("/login")
    for _ in range(config.LOGIN_MAX_FAILS):
        app.post("/login", {"username": "etsuran", "password": "wrong"})
    res = app.post("/login", {"username": "etsuran", "password": "demo-pass-2026"})
    assert "/login" in res.location
    assert User.get(User.username == "etsuran").is_locked


def test_javascript_url_rejected(app):
    login(app, "admin")
    csrf = page_csrf(app)
    it = Item.select().first()
    n = WebTarget.select().count()
    app.post(f"/items/{it.id}/web-targets", {"_csrf": csrf, "url": "javascript:alert(1)"})
    assert WebTarget.select().count() == n
    # 既存データに不正なURLがあってもリンクにしない
    WebTarget.create(item=it, url="javascript:alert(document.cookie)")
    res = app.get(f"/items/{it.id}")
    assert 'href="javascript:' not in res.text


def test_item_code_validated(app):
    login(app, "admin")
    csrf = page_csrf(app)
    res = app.post("/items/new", {"_csrf": csrf, "code": "X-->-<script>", "name": "テスト"})
    assert not Item.select().where(Item.name == "テスト").exists()
    res = app.post("/items/new", {"_csrf": csrf, "code": "../../evil", "name": "テスト"})
    assert not Item.select().where(Item.name == "テスト").exists()
    app.post("/items/new", {"_csrf": csrf, "code": "T-100", "name": "テスト"})
    assert Item.select().where(Item.code == "T-100").exists()


def test_body_is_escaped(app):
    login(app, "admin")
    csrf = page_csrf(app)
    it = Item.select().first()
    res = app.post(f"/items/{it.id}/versions/new",
                   {"_csrf": csrf, "title": "<img src=x onerror=alert(1)>", "body": "<script>alert(1)</script>\n**<b>x</b>**"})
    v = ItemVersion.select().order_by(ItemVersion.id.desc()).first()
    html = app.get(f"/versions/{v.id}").text
    assert "<script>alert(1)</script>" not in html
    assert "<img src=x" not in html


def test_security_headers(app):
    login(app, "etsuran")
    res = app.get("/")
    assert "script-src 'self'" in res.headers["Content-Security-Policy"]
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "<script>" not in res.text.replace("<script src=", "")  # インラインスクリプトなし
    pv = app.get("/web/preview")
    assert "default-src 'none'" in pv.headers["Content-Security-Policy"]


def test_logout_requires_post(app):
    login(app, "etsuran")
    app.get("/logout")
    assert app.get("/").status_int == 200  # GET ではログアウトしない
    csrf = page_csrf(app)
    app.post("/logout", {"_csrf": csrf})
    assert app.get("/").status_int == 302


def test_password_change_revokes_other_sessions(app):
    login(app, "etsuran")
    other = Session.select().count()
    csrf = page_csrf(app, "/account/password")
    app.post("/account/password", {"_csrf": csrf, "current": "demo-pass-2026",
                                   "new": "new-pass-2026!", "new2": "new-pass-2026!"})
    u = User.get(User.username == "etsuran")
    assert Session.select().where(Session.user == u).count() == 1
    assert other >= 1


def test_api_token(app):
    app.reset()
    app.get("/api/v1/status", status=401)
    app.get("/api/v1/status?token=demo-api-token", status=401)  # URL のトークンは受け付けない
    res = app.get("/api/v1/status", headers={"Authorization": "Bearer demo-api-token"})
    assert res.json["items"]
    res = app.get("/api/v1/web-items", headers={"Authorization": "Bearer demo-api-token"})
    assert "items" in res.json
    Setting.set_value("api_token", "")
    app.get("/api/v1/status", headers={"Authorization": "Bearer "}, status=401)


def test_xff_not_trusted_by_default(app):
    app.get("/login")
    app.post("/login", {"username": "nobody", "password": "x"},
             headers={"X-Forwarded-For": "6.6.6.6"})
    log = AuditLog.select().where(AuditLog.action == "login_failed").order_by(AuditLog.id.desc()).first()
    assert log.ip == "127.0.0.1"


def test_csv_formula_escaped(app):
    login(app, "admin")
    it = Item.select().first()
    it.name = "=HYPERLINK(\"http://evil\")"
    it.save()
    data = app.get("/admin/csv/export/items").body.decode("utf-8-sig")
    assert "'=HYPERLINK" in data


def test_backup_has_no_sessions(app):
    login(app, "admin")
    data = app.get("/admin/backup/download").body
    import sqlite3
    import tempfile
    import os
    with zipfile.ZipFile(io.BytesIO(data)) as z, tempfile.TemporaryDirectory() as td:
        z.extract("mednotice.sqlite3", td)
        con = sqlite3.connect(os.path.join(td, "mednotice.sqlite3"))
        assert con.execute("SELECT COUNT(*) FROM session").fetchone()[0] == 0
        con.close()


def test_setup_closed_after_first_admin(app):
    res = app.get("/setup")
    assert res.status_int == 302
    res = app.post("/setup", {"hospital_name": "x", "username": "evil", "display_name": "x",
                              "password": "aaaa-bbbb-1", "password2": "aaaa-bbbb-1"})
    assert not User.select().where(User.username == "evil").exists()


def test_forbid_self_approval(app):
    from mednotice import services
    login(app, "shonin")
    csrf = page_csrf(app)
    it = Item.select().first()
    u = User.get(User.username == "shonin")
    v = services.create_version(it, u, "自己承認テスト", "本文")
    services.submit_version(v, u)
    Setting.set_value("forbid_self_approval", "1")
    app.post(f"/versions/{v.id}/approve", {"_csrf": csrf})
    assert ItemVersion.get_by_id(v.id).status == "pending"
    Setting.set_value("forbid_self_approval", "0")
    app.post(f"/versions/{v.id}/approve", {"_csrf": csrf})
    assert ItemVersion.get_by_id(v.id).status in ("approved", "current")
