# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""主要画面が各権限で表示できることの確認。"""
import pytest

from conftest import login
from mednotice.models import Item, ItemVersion, Location, Inspection, BasisMaster

PAGES_VIEWER = [
    "/", "/items", "/approvals", "/tasks", "/locations", "/inspections", "/web", "/web/export",
    "/web/preview", "/basis", "/basis?all=1", "/reports/audit", "/reports/audit?detail=1",
    "/reports/audit?date=2020-01-01", "/admin/remind.txt", "/account/password",
]
PAGES_ADMIN = [
    "/admin/settings", "/admin/users", "/admin/users/new", "/admin/departments", "/admin/csv",
    "/admin/backup", "/admin/audit-log", "/admin/audit-log?views=1&page=abc", "/items/new",
    "/locations/new", "/basis/new",
]


@pytest.mark.parametrize("path", PAGES_VIEWER)
def test_viewer_pages(app, path):
    login(app, "etsuran")
    res = app.get(path)
    assert res.status_int == 200


@pytest.mark.parametrize("path", PAGES_ADMIN)
def test_admin_pages(app, path):
    login(app, "admin")
    assert app.get(path).status_int == 200


def test_detail_pages(app):
    login(app, "admin")
    it = Item.select().first()
    v = ItemVersion.select().first()
    loc = Location.select().first()
    ins = Inspection.select().first()
    b = BasisMaster.select().first()
    for path in [f"/items/{it.id}", f"/items/{it.id}/edit", f"/items/{it.id}/versions/new",
                 f"/versions/{v.id}", f"/locations/{loc.id}", f"/locations/{loc.id}/edit",
                 f"/locations/{loc.id}/inspect", f"/inspections/{ins.id}", f"/basis/{b.id}",
                 f"/basis/{b.id}/edit", f"/basis/{b.id}/revise"]:
        assert app.get(path).status_int == 200, path


def test_downloads(app):
    login(app, "admin")
    v = ItemVersion.select().where(ItemVersion.status == "current").first()
    loc = Location.select().first()
    assert app.get(f"/versions/{v.id}/pdf").content_type == "application/pdf"
    assert app.get(f"/locations/{loc.id}/pdf").content_type == "application/pdf"
    assert app.get("/web/export.zip").content_type == "application/zip"
    assert app.get("/reports/audit.csv").content_type.startswith("text/csv")
    for kind in ["items", "basis", "locations", "postings", "webpostings", "users", "audit"]:
        assert app.get(f"/admin/csv/export/{kind}").status_int == 200
    assert app.get("/admin/backup/download").content_type == "application/zip"


def test_not_logged_in_redirects(app):
    res = app.get("/items")
    assert res.status_int == 302 and "/login?next=" in res.location


def test_unknown_page_404(app):
    login(app, "etsuran")
    assert app.get("/no-such-page", status=404).status_int == 404
    assert app.get("/items/999999", status=404).status_int == 404
