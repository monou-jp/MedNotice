# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""業務の流れ（セットアップ → 事項登録 → 版の申請・承認 → 差し替え → 監査用一覧）の確認。"""
import datetime as dt
import io
import zipfile

from conftest import login, page_csrf, csrf_of
from mednotice import csvio, markup, services, demo
from mednotice.models import (
    Item, ItemVersion, Location, Task, Posting, User, Setting, BasisMaster, ItemBasis,
)


def test_initial_setup(empty_app):
    app = empty_app
    assert "/setup" in app.get("/").location or "/setup" in app.get("/login").location
    res = app.post("/setup", {
        "hospital_name": "テスト病院", "username": "boss", "display_name": "管理者",
        "password": "secret-pass-1", "password2": "secret-pass-1",
        "departments": "医事課\n総務課", "locations": "L-01,玄関,共用\nL-02,外来,外来",
        "load_samples": "1",
    })
    assert res.status_int == 302
    assert User.get(User.username == "boss").role == "admin"
    assert Location.select().count() == 2
    assert BasisMaster.select().where(BasisMaster.is_sample == True).count() > 0  # noqa: E712
    assert Setting.get_value("hospital_name") == "テスト病院"
    assert app.get("/").status_int == 200  # セットアップ後はログイン済み


def test_version_workflow_creates_tasks(app):
    login(app, "admin")
    csrf = page_csrf(app)
    loc = Location.select().first()
    app.post("/items/new", {"_csrf": csrf, "code": "T-1", "name": "テスト事項", "category": "その他",
                            "requires_onsite": "1", "review_months": "12"})
    it = Item.get(Item.code == "T-1")
    app.post(f"/items/{it.id}/locations", {"_csrf": csrf, "locations": [str(loc.id), "abc"]})
    app.post(f"/items/{it.id}/versions/new", {"_csrf": csrf, "title": "見出し", "body": "# 大見出し\n- a",
                                              "action": "submit"})
    v = ItemVersion.get(ItemVersion.item == it)
    assert v.status == "pending"
    app.post(f"/versions/{v.id}/approve", {"_csrf": csrf})
    v = ItemVersion.get_by_id(v.id)
    assert v.status == "current"
    t = Task.get((Task.item == it) & (Task.status == "open") & (Task.kind == "onsite"))
    app.post(f"/tasks/{t.id}/done", {"_csrf": csrf, "back": "/tasks"})
    assert Task.get_by_id(t.id).status == "done"
    p = Posting.get((Posting.item == it) & (Posting.location == loc))
    assert p.version_id == v.id
    st = services.ItemStatus(Item.get_by_id(it.id))
    assert not [a for a in st.alerts if a[1] in ("onsite_missing", "onsite_old")]


def test_future_effective_date_promotes_later(app):
    login(app, "admin")
    it = Item.select().join(ItemVersion).where(ItemVersion.status == "current").first()
    u = User.get(User.username == "admin")
    v = services.create_version(it, u, "来月から", "本文")
    services.submit_version(v, u)
    services.approve_version(v, u, dt.date.today() + dt.timedelta(days=30))
    assert ItemVersion.get_by_id(v.id).status == "approved"
    ItemVersion.update(effective_from=dt.date.today()).where(ItemVersion.id == v.id).execute()
    assert services.promote_due_versions() >= 1
    assert ItemVersion.get_by_id(v.id).status == "current"


def test_csv_roundtrip(app):
    data = csvio.export_items()
    res = csvio.import_items(data)
    assert res.created == 0 and res.updated == Item.select().count(), res.errors
    res = csvio.import_basis(csvio.export_basis())
    assert not res.errors
    res = csvio.import_locations(csvio.export_locations())
    assert not res.errors


def test_csv_import_sjis_and_validation(app):
    head = ",".join(csvio.ITEM_HEADER)
    rows = [head,
            "N-1,新規事項,その他,,,要,不要,,12,,,,https://example.jp/a,1,0,,,,見出し,本文",
            "bad/code,不正,その他,,,要,不要,,12,,,,,1,0,,,,,",
            "N-2,URL不正,その他,,,要,要,,12,,,,javascript:alert(1),1,0,,,,,"]
    res = csvio.import_items("\r\n".join(rows).encode("cp932"))
    assert res.created == 1
    assert len(res.errors) == 2
    assert ItemVersion.get(ItemVersion.item == Item.get(Item.code == "N-1")).status == "current"


def test_basis_revise_carries_items(app):
    login(app, "admin")
    csrf = page_csrf(app)
    link = ItemBasis.select().first()
    old = link.basis
    vf = (old.valid_from or dt.date(2020, 1, 1)) + dt.timedelta(days=400)
    res = app.post(f"/basis/{old.id}/revise", {"_csrf": csrf, "lineage_code": old.lineage_code,
                                               "title": old.title + "（改定）", "category": old.category,
                                               "valid_from": vf.isoformat()})
    new = BasisMaster.select().where(BasisMaster.lineage_code == old.lineage_code).order_by(BasisMaster.id.desc()).first()
    assert new.id != old.id
    assert ItemBasis.select().where((ItemBasis.basis == new) & (ItemBasis.item == link.item)).exists()
    assert BasisMaster.get_by_id(old.id).valid_to == vf - dt.timedelta(days=1)


def test_retire_creates_remove_tasks(app):
    login(app, "shonin")
    csrf = page_csrf(app)
    it = Item.select().join(Posting).where(Posting.removed_on.is_null()).first()
    app.post(f"/items/{it.id}/retire", {"_csrf": csrf})
    assert not Item.get_by_id(it.id).active
    assert Task.select().where((Task.item == it) & (Task.kind == "remove") & (Task.status == "open")).exists()


def test_web_export_zip(app):
    login(app, "admin")
    data = app.get("/web/export.zip").body
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        assert "keiji.html" in names and "items.json" in names
        assert all(not n.startswith("/") and ".." not in n for n in names)
        html = z.read("keiji.html").decode()
        assert "<!-- mednotice:" in html


def test_backup_restore_roundtrip(app):
    from mednotice import backup
    n = Item.select().count()
    data = backup.create_backup_bytes()
    Item.delete().execute()
    assert Item.select().count() == 0
    backup.restore_backup_bytes(data)
    assert Item.select().count() == n


def test_markup():
    html = markup.to_html("# 見出し\n- a\n- b\n\n| 曜日 | 午前 |\n|---|---|\n| 月 | 山田 |\n!! 注意 **太字**")
    assert '<h3 class="mn-h1">見出し</h3>' in html
    assert "<thead><tr><th>曜日</th>" in html
    assert "<strong>太字</strong>" in html


def test_demo_does_not_wipe_real_data(app):
    from mednotice import config
    Setting.set_value("demo_data", "0")
    Setting.set_value("demo_last_reset", "")
    n = Item.select().count()
    old = config.DEMO_MODE
    config.DEMO_MODE = True
    try:
        assert demo.maybe_auto_reset() is False
    finally:
        config.DEMO_MODE = old
    assert Item.select().count() == n


def test_auto_migration_adds_columns(app):
    from mednotice.models import db, init_db
    db.execute_sql("ALTER TABLE item DROP COLUMN web_anchor")
    init_db()
    assert "web_anchor" in {c.name for c in db.get_columns("item")}


def test_sample_data_csv_imports(empty_app):
    import pathlib
    base = pathlib.Path(__file__).resolve().parent.parent / "sample_data"
    for name, fn in [("basis.csv", csvio.import_basis), ("locations.csv", csvio.import_locations),
                     ("items.csv", csvio.import_items)]:
        res = fn((base / name).read_bytes())
        assert not res.errors, (name, res.errors)
        assert res.created > 0
