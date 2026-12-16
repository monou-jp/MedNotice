# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""掲示場所・点検・Web掲載・根拠マスタ・監査用レポート。"""
import datetime as dt

from bottle import request, response

from . import services, pdf, files, webexport, urlcheck, markup
from .auth import require, audit
from .models import (
    db, now, today, Item, ItemVersion, BasisMaster, ItemBasis, Department, Location, ItemLocation,
    Posting, WebTarget, WebPosting, Task, Inspection, InspectionResult, Setting, INSPECTION_RESULTS,
)
from .routes_items import get_or_404, safe_date
from .services import ItemStatus
from .web import app, render, form, form_bool, form_int, form_list, go, send_bytes


# ---------------------------------------------------------------- 掲示場所

@app.get("/locations")
@require("viewer")
def locations():
    rows = []
    for loc in Location.select().order_by(Location.active.desc(), Location.sort_order, Location.code):
        links = list(loc.item_links)
        ok = bad = 0
        for l in links:
            if not l.item.active or not l.item.requires_onsite:
                continue
            p = services.current_posting(l.item, loc)
            cur = l.item.current_version
            if p and cur and p.version_id == cur.id:
                ok += 1
            else:
                bad += 1
        open_tasks = Task.select().where((Task.location == loc) & (Task.status == "open")).count()
        rows.append(dict(loc=loc, total=ok + bad, ok=ok, bad=bad, open_tasks=open_tasks))
    return render("locations.html", rows=rows)


def _loc_form_ctx(loc=None):
    return dict(loc=loc, depts=Department.select().order_by(Department.sort_order),
                default_days=Setting.get_int("inspection_interval_days", 90))


def _save_loc(loc):
    code, name = form("code"), form("name")
    if not code or not name:
        raise ValueError("コードと名称は必須です。")
    if Location.get_or_none((Location.code == code) & (Location.id != (loc.id if loc else 0))):
        raise ValueError(f"コード {code} は既に使われています。")
    data = dict(code=code, name=name, area=form("area"), floor=form("floor"),
                department=form_int("department") or None, inspection_days=form_int("inspection_days", 90),
                note=form("note"), active=form_bool("active") if loc else True,
                sort_order=form_int("sort_order"))
    if loc is None:
        return Location.create(**data)
    for k, v in data.items():
        setattr(loc, k, v)
    loc.save()
    return loc


@app.get("/locations/new")
@require("editor")
def loc_new():
    return render("location_form.html", **_loc_form_ctx())


@app.post("/locations/new")
@require("editor")
def loc_create():
    try:
        loc = _save_loc(None)
    except ValueError as e:
        go("/locations/new", str(e), "danger")
    audit("create", "location", loc.id, f"掲示場所を登録: {loc.code} {loc.name}")
    go(f"/locations/{loc.id}", "登録しました。")


@app.get("/locations/<lid:int>/edit")
@require("editor")
def loc_edit(lid):
    return render("location_form.html", **_loc_form_ctx(get_or_404(Location, lid)))


@app.post("/locations/<lid:int>/edit")
@require("editor")
def loc_update(lid):
    loc = get_or_404(Location, lid)
    try:
        _save_loc(loc)
    except ValueError as e:
        go(f"/locations/{lid}/edit", str(e), "danger")
    audit("update", "location", loc.id, f"掲示場所を更新: {loc.code} {loc.name}")
    go(f"/locations/{lid}", "更新しました。")


def location_rows(loc):
    rows = []
    for l in loc.item_links.join(Item).order_by(Item.sort_order, Item.code):
        it = l.item
        cur = it.current_version
        p = services.current_posting(it, loc)
        state = "na" if not it.active else ("missing" if p is None else ("old" if cur and p.version_id != cur.id else "ok"))
        rows.append(dict(item=it, link=l, cur=cur, posting=p, state=state))
    # 割当がないのに掲示中のもの（撤去漏れ）
    linked = {r["item"].id for r in rows}
    extra = [p for p in Posting.select().where((Posting.location == loc) & (Posting.removed_on.is_null()))
             if p.item_id not in linked]
    return rows, extra


@app.get("/locations/<lid:int>")
@require("viewer")
def loc_detail(lid):
    loc = get_or_404(Location, lid)
    rows, extra = location_rows(loc)
    history = (Posting.select().where(Posting.location == loc)
               .order_by(Posting.posted_on.desc(), Posting.id.desc()).limit(100))
    inspections = loc.inspections.order_by(Inspection.inspected_on.desc()).limit(20)
    tasks = Task.select().where((Task.location == loc) & (Task.status == "open")).order_by(Task.due_date)
    return render("location_detail.html", loc=loc, rows=rows, extra=extra, history=history,
                  inspections=inspections, tasks=tasks, layouts=pdf.LAYOUTS)


@app.post("/locations/<lid:int>/post")
@require("poster")
def loc_post(lid):
    """掲示の実績を直接登録する（初期登録・作業外の貼り替えの記録）。"""
    loc = get_or_404(Location, lid)
    it = get_or_404(Item, form_int("item"))
    v = it.current_version
    if not v:
        go(f"/locations/{lid}", "現行版がない事項は掲示登録できません。", "danger")
    try:
        on = safe_date("posted_on") or today()
        with db.atomic():
            p = services.post_onsite(it, loc, v, on, request.user, form("note"))
            files.save_uploads(request.files.getall("photos"), "posting", p.id, request.user, images_only=True)
            # 同じ内容の未完了作業があれば完了扱い
            for t in Task.select().where((Task.item == it) & (Task.location == loc) & (Task.status == "open")
                                         & (Task.kind == "onsite") & (Task.version == v)):
                t.status, t.done_by, t.done_at, t.note = "done", request.user, now(), "掲示登録により完了"
                t.save()
    except (ValueError, files.UploadError) as e:
        go(f"/locations/{lid}", str(e), "danger")
    audit("post", "location", loc.id, f"掲示を登録: {it.code} {v.label} @ {loc.name}")
    go(f"/locations/{lid}", "掲示を登録しました。")


@app.post("/postings/<pid:int>/photos")
@require("poster")
def posting_photos(pid):
    p = get_or_404(Posting, pid)
    try:
        saved = files.save_uploads(request.files.getall("photos"), "posting", p.id, request.user, images_only=True)
    except files.UploadError as e:
        go(form("back") or f"/locations/{p.location_id}", str(e), "danger")
    audit("upload", "posting", p.id, f"掲示写真を追加: {p.item.code} @ {p.location.name}（{len(saved)}枚）")
    go(form("back") or f"/locations/{p.location_id}", f"写真を{len(saved)}枚追加しました。")


@app.get("/locations/<lid:int>/pdf")
@require("viewer")
def loc_pdf(lid):
    loc = get_or_404(Location, lid)
    rows, _ = location_rows(loc)
    only = request.query.get("only") or ""
    vs = [r["cur"] for r in rows if r["cur"] and r["item"].active and (only != "bad" or r["state"] != "ok")]
    lay = request.query.get("layout") or None
    data = pdf.build_posters(vs, lay if lay in pdf.LAYOUTS else None)
    audit("export", "location", loc.id, f"掲示場所の掲示物PDFを一括出力: {loc.name}（{len(vs)}件）")
    response.content_type = "application/pdf"
    from urllib.parse import quote
    response.set_header("Content-Disposition", f"inline; filename*=UTF-8''{quote(f'掲示物_{loc.code}.pdf')}")
    return data


# ---------------------------------------------------------------- 点検

@app.get("/locations/<lid:int>/inspect")
@require("poster")
def inspect_form(lid):
    loc = get_or_404(Location, lid)
    rows, extra = location_rows(loc)
    return render("inspection_form.html", loc=loc, rows=[r for r in rows if r["item"].active], extra=extra)


@app.post("/locations/<lid:int>/inspect")
@require("poster")
def inspect_post(lid):
    loc = get_or_404(Location, lid)
    rows, _ = location_rows(loc)
    try:
        on = safe_date("inspected_on") or today()
        with db.atomic():
            ins = Inspection.create(location=loc, inspected_on=on, inspector=request.user, note=form("note"))
            ng = False
            for r in rows:
                if not r["item"].active:
                    continue
                res = form(f"r_{r['item'].id}") or "ok"
                if res not in INSPECTION_RESULTS:
                    res = "ok"
                ng = ng or res != "ok"
                InspectionResult.create(inspection=ins, item=r["item"], expected_version=r["cur"], result=res,
                                        note=form(f"n_{r['item'].id}"))
            if form("extra_note"):
                ng = True
                ins.note = (ins.note + "\n不要な掲示: " + form("extra_note")).strip()
            ins.overall = "ng" if ng else "ok"
            ins.save()
            files.save_uploads(request.files.getall("photos"), "inspection", ins.id, request.user, images_only=True)
            if not loc.last_inspected or on > loc.last_inspected:
                loc.last_inspected = on
                loc.save()
    except (ValueError, files.UploadError) as e:
        go(f"/locations/{lid}/inspect", str(e), "danger")
    audit("inspect", "location", loc.id, f"掲示点検: {loc.name} 結果={'要対応あり' if ng else '適正'}")
    go(f"/inspections/{ins.id}", "点検結果を記録しました。")


@app.get("/inspections")
@require("viewer")
def inspections():
    rows = Inspection.select().order_by(Inspection.inspected_on.desc(), Inspection.id.desc()).limit(300)
    due = [l for l in Location.select().where(Location.active == True).order_by(Location.sort_order)  # noqa
           if l.next_inspection is None or l.next_inspection <= today() + dt.timedelta(days=7)]
    return render("inspections.html", rows=rows, due=due)


@app.get("/inspections/<iid:int>")
@require("viewer")
def inspection_detail(iid):
    ins = get_or_404(Inspection, iid)
    return render("inspection_detail.html", ins=ins)


# ---------------------------------------------------------------- Web掲載

@app.get("/web")
@require("viewer")
def web_index():
    services.promote_due_versions()
    rows = []
    for t in (WebTarget.select().join(Item).where(Item.active == True)  # noqa
              .order_by(Item.sort_order, Item.code, WebTarget.id)):
        cur = t.item.current_version
        wp = services.current_web_posting(t)
        onsite_vers = {p.version_id for p in Posting.select().where(
            (Posting.item == t.item) & (Posting.removed_on.is_null()))}
        state = "missing" if wp is None else ("old" if cur and wp.version_id != cur.id else "ok")
        mismatch = bool(wp and onsite_vers and onsite_vers != {wp.version_id})
        rows.append(dict(t=t, cur=cur, wp=wp, state=state, mismatch=mismatch,
                         onsite_vers=sorted(ItemVersion.get_by_id(x).version_no for x in onsite_vers)))
    no_target = [i for i in Item.select().where((Item.active == True) & (Item.requires_web == True))  # noqa
                 if not i.web_targets.where(WebTarget.active == True).exists()]  # noqa
    return render("web.html", rows=rows, no_target=no_target, check_enabled=urlcheck.enabled())


@app.post("/items/<iid:int>/web-targets")
@require("editor")
def web_target_add(iid):
    it = get_or_404(Item, iid)
    u = form("url")
    if not u:
        go(f"/items/{iid}#web", "URLを入力してください。", "danger")
    try:
        u = services.validate_url(u)
    except ValueError as e:
        go(f"/items/{iid}#web", str(e), "danger")
    t = WebTarget.create(item=it, url=u, label=form("label"), check_keyword=form("check_keyword"))
    v = it.current_version
    if v and it.requires_web:
        Task.create(kind="web", item=it, version=v, web_target=t, due_date=today(), note="掲載先の追加")
    audit("create", "web_target", t.id, f"掲載先URLを登録: {it.code} {u}")
    go(f"/items/{iid}#web", "掲載先を登録しました。")


@app.post("/web-targets/<tid:int>/edit")
@require("editor")
def web_target_edit(tid):
    t = get_or_404(WebTarget, tid)
    if form("delete") == "1":
        t.active = False
        t.save()
        Task.update(status="cancelled", note="掲載先の無効化").where(
            (Task.web_target == t) & (Task.status == "open")).execute()
        audit("update", "web_target", t.id, f"掲載先を無効化: {t.item.code} {t.url}")
        go(f"/items/{t.item_id}#web", "掲載先を無効にしました。")
    try:
        new_url = services.validate_url(form("url")) if form("url") else t.url
    except ValueError as e:
        go(f"/items/{t.item_id}#web", str(e), "danger")
    t.url, t.label, t.check_keyword = new_url, form("label"), form("check_keyword")
    t.save()
    audit("update", "web_target", t.id, f"掲載先を更新: {t.item.code} {t.url}")
    go(f"/items/{t.item_id}#web", "更新しました。")


@app.post("/web-targets/<tid:int>/publish")
@require("editor")
def web_target_publish(tid):
    """Web掲載の実績を直接登録する（現行版を掲載した記録）。"""
    t = get_or_404(WebTarget, tid)
    v = t.item.current_version
    if not v:
        go(f"/items/{t.item_id}#web", "現行版がありません。", "danger")
    try:
        on = safe_date("published_on") or today()
    except ValueError as e:
        go(f"/items/{t.item_id}#web", str(e), "danger")
    services.publish_web(t, v, on, request.user, form("note"))
    for task in Task.select().where((Task.web_target == t) & (Task.status == "open") & (Task.kind == "web")
                                    & (Task.version == v)):
        task.status, task.done_by, task.done_at, task.note = "done", request.user, now(), "掲載登録により完了"
        task.save()
    audit("publish", "web_target", t.id, f"Web掲載を登録: {t.item.code} {v.label} {t.url}")
    go(form("back") or f"/items/{t.item_id}#web", "掲載を登録しました。")


@app.post("/web-targets/<tid:int>/check")
@require("editor")
def web_target_check(tid):
    t = get_or_404(WebTarget, tid)
    try:
        r = urlcheck.check_target(t)
    except urlcheck.CheckDisabled as e:
        go(form("back") or "/web", str(e), "warning")
    audit("url_check", "web_target", t.id, f"URL点検: {t.item.code} {t.url} → {r}")
    go(form("back") or "/web", f"点検しました：{t.last_check_detail}", "info" if r in ("ok", "keyword") else "warning")


@app.post("/web/check-all")
@require("editor")
def web_check_all():
    try:
        res = urlcheck.check_all()
    except urlcheck.CheckDisabled as e:
        go("/web", str(e), "warning")
    ok = sum(1 for r in res.values() if r == "ok")
    audit("url_check", "system", "", f"URL一括点検 {len(res)} 件（現行版確認 {ok} 件）")
    go("/web", f"{len(res)} 件を点検しました（現行版を確認 {ok} 件）。")


@app.get("/web/export")
@require("viewer")
def web_export():
    pairs = webexport.export_items(require_web=request.query.get("all") != "1")
    return render("web_export.html", pairs=pairs, all=request.query.get("all") == "1",
                  fragments={it.id: webexport.item_fragment(it, v) for it, v in pairs},
                  body_html=webexport.list_page(pairs, standalone=False), css=webexport.EMBED_CSS)


@app.get("/web/export.zip")
@require("viewer")
def web_export_zip():
    data, n = webexport.build_zip(require_web=request.query.get("all") != "1")
    audit("export", "web", "", f"ホームページ用HTMLを書き出し（{n}件）")
    return send_bytes(data, f"mednotice-web-{today():%Y%m%d}.zip", "application/zip")


@app.get("/web/preview")
@require("viewer")
def web_preview():
    pairs = webexport.export_items(require_web=request.query.get("all") != "1")
    html = webexport.list_page(pairs, asset_base="")
    # プレビューでは添付を本システムの配信URLに差し替える
    from .auth import url
    for it, v in pairs:
        for i, f in enumerate(v.files(), 1):
            html = html.replace(f'"{webexport._file_name(v, f, i)}"', f'"{url("/files/" + str(f.id))}"')
    # 書き出しHTMLはスクリプトを含まない。念のためプレビューではスクリプトを一切実行させない
    response.set_header("Content-Security-Policy",
                        "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'")
    return html


# ---------------------------------------------------------------- 根拠マスタ

@app.get("/basis")
@require("viewer")
def basis_list():
    show_all = request.query.get("all") == "1"
    q = BasisMaster.select().order_by(BasisMaster.category, BasisMaster.lineage_code, BasisMaster.valid_from.desc())
    rows = list(q)
    if not show_all:
        rows = [b for b in rows if b.valid_to is None or b.valid_to >= today()]
    counts = {}
    for l in ItemBasis.select():
        counts[l.basis_id] = counts.get(l.basis_id, 0) + 1
    return render("basis.html", rows=rows, show_all=show_all, counts=counts)


@app.get("/basis/<bid:int>")
@require("viewer")
def basis_detail(bid):
    b = get_or_404(BasisMaster, bid)
    history = BasisMaster.select().where(BasisMaster.lineage_code == b.lineage_code).order_by(BasisMaster.valid_from.desc())
    items = Item.select().join(ItemBasis).where(ItemBasis.basis == b).order_by(Item.code)
    return render("basis_detail.html", b=b, history=history, items=items)


def _basis_data():
    if not form("lineage_code") or not form("title"):
        raise ValueError("系列コードと名称は必須です。")
    return dict(lineage_code=form("lineage_code"), category=form("category"), title=form("title"),
                reference=form("reference"), requirement=form("requirement"),
                requires_onsite=form_bool("requires_onsite"), requires_web=form_bool("requires_web"),
                valid_from=safe_date("valid_from"), valid_to=safe_date("valid_to"),
                is_sample=form_bool("is_sample"), note=form("note"), source_system=form("source_system"),
                updated_at=now())


@app.get("/basis/new")
@require("editor")
def basis_new():
    return render("basis_form.html", b=None, mode="new")


@app.post("/basis/new")
@require("editor")
def basis_create():
    try:
        b = BasisMaster.create(**_basis_data())
    except ValueError as e:
        go("/basis/new", str(e), "danger")
    audit("create", "basis", b.id, f"根拠を登録: {b.lineage_code} {b.title}")
    go(f"/basis/{b.id}", "登録しました。")


@app.get("/basis/<bid:int>/edit")
@require("editor")
def basis_edit(bid):
    return render("basis_form.html", b=get_or_404(BasisMaster, bid), mode="edit")


@app.post("/basis/<bid:int>/edit")
@require("editor")
def basis_update(bid):
    b = get_or_404(BasisMaster, bid)
    try:
        for k, v in _basis_data().items():
            setattr(b, k, v)
    except ValueError as e:
        go(f"/basis/{bid}/edit", str(e), "danger")
    b.save()
    audit("update", "basis", b.id, f"根拠を修正（誤記訂正）: {b.lineage_code} {b.title}")
    go(f"/basis/{bid}", "更新しました。")


@app.get("/basis/<bid:int>/revise")
@require("editor")
def basis_revise_form(bid):
    return render("basis_form.html", b=get_or_404(BasisMaster, bid), mode="revise")


@app.post("/basis/<bid:int>/revise")
@require("editor")
def basis_revise(bid):
    """制度改定：新しい版を作り、旧版の適用終了日を締め、掲示事項の紐付けを引き継ぐ。"""
    old = get_or_404(BasisMaster, bid)
    try:
        data = _basis_data()
        if not data["valid_from"]:
            raise ValueError("改定版には適用開始日が必要です。")
        if old.valid_from and data["valid_from"] <= old.valid_from:
            raise ValueError("適用開始日は旧版の適用開始日より後にしてください。")
    except ValueError as e:
        go(f"/basis/{bid}/revise", str(e), "danger")
    data["lineage_code"] = old.lineage_code
    with db.atomic():
        new = BasisMaster.create(**data)
        old.valid_to = data["valid_from"] - dt.timedelta(days=1)
        old.save()
        items = [l.item for l in ItemBasis.select().where(ItemBasis.basis == old)]
        for it in items:
            ItemBasis.get_or_create(item=it, basis=new)
            # 改定に伴う見直しを促す：次回見直し日を新版の適用開始日に前倒し
            if not it.next_review_date or it.next_review_date > data["valid_from"]:
                it.next_review_date = max(today(), data["valid_from"] - dt.timedelta(days=14))
                it.save()
    audit("revise", "basis", new.id, f"根拠を改定: {old.lineage_code} 適用開始 {new.valid_from}（関連事項 {len(items)} 件の見直し日を前倒し）")
    go(f"/basis/{new.id}", f"改定版を登録しました。関連する掲示事項 {len(items)} 件の見直し期限を前倒ししました。")


# ---------------------------------------------------------------- 監査用レポート

def audit_rows(ref_date):
    rows = []
    for it in Item.select().order_by(Item.sort_order, Item.code):
        if not it.active and (not it.retired_at or it.retired_at < ref_date):
            continue
        # 基準日時点で有効だった版（現行版または旧版の適用期間内）
        v_at = (ItemVersion.select().where(
            (ItemVersion.item == it) & (ItemVersion.status.in_(["current", "superseded"]))
            & (ItemVersion.effective_from <= ref_date)
            & ((ItemVersion.effective_to.is_null()) | (ItemVersion.effective_to > ref_date)))
            .order_by(ItemVersion.version_no.desc()).first())
        postings = list(Posting.select().where(
            (Posting.item == it) & (Posting.posted_on <= ref_date)
            & ((Posting.removed_on.is_null()) | (Posting.removed_on > ref_date))))
        webs = list(WebPosting.select().join(WebTarget).where(
            (WebTarget.item == it) & (WebPosting.published_on <= ref_date)
            & ((WebPosting.unpublished_on.is_null()) | (WebPosting.unpublished_on > ref_date))))
        bases = [b for b in it.bases() if b.is_valid_on(ref_date)] or list(it.bases())
        versions = list(it.versions.where(ItemVersion.status.in_(["current", "superseded"]))
                        .order_by(ItemVersion.version_no.desc()))
        missing_locs = []
        if it.requires_onsite:
            posted = {p.location_id for p in postings}
            missing_locs = [l.location for l in it.location_links if l.location_id not in posted]
        rows.append(dict(item=it, v=v_at, postings=postings, webs=webs, bases=bases, versions=versions,
                         missing_locs=missing_locs,
                         st=ItemStatus(it) if ref_date == today() else None))
    return rows


@app.get("/reports/audit")
@require("viewer")
def report_audit():
    try:
        ref = services.parse_date(request.query.get("date")) or today()
    except ValueError:
        ref = today()
    rows = audit_rows(ref)
    audit("view", "report", "audit", f"監査用一覧を表示（基準日 {ref}）")
    return render("report_audit.html", rows=rows, ref=ref, detail=request.query.get("detail") == "1")


@app.get("/reports/audit.csv")
@require("viewer")
def report_audit_csv():
    from .csvio import write_csv
    try:
        ref = services.parse_date(request.query.get("date")) or today()
    except ValueError:
        ref = today()
    out = []
    for r in audit_rows(ref):
        it, v = r["item"], r["v"]
        out.append([
            it.code, it.name, it.category, it.department.name if it.department else "",
            " / ".join(f"[{b.category}] {b.title}（{b.reference}）" for b in r["bases"]),
            "要" if it.requires_onsite else "不要", "要" if it.requires_web else "不要",
            v.label if v else "", v.effective_from.isoformat() if v and v.effective_from else "",
            " / ".join(f"{p.location.name}:v{p.version.version_no}({p.posted_on}〜)" for p in r["postings"]),
            " / ".join(l.name for l in r["missing_locs"]),
            " / ".join(f"{w.target.url}:v{w.version.version_no}({w.published_on}〜)" for w in r["webs"]),
            it.next_review_date.isoformat() if it.next_review_date else "",
            " / ".join(f"{x.label}:{x.effective_from}〜{x.effective_to or ''}" for x in r["versions"]),
        ])
    audit("export", "report", "audit", f"監査用一覧CSVを出力（基準日 {ref}）")
    data = write_csv(["コード", "掲示事項", "区分", "担当部署", "根拠", "院内掲示", "Web掲載", "基準日の版",
                      "版の適用日", "院内掲示状況", "未掲示の場所", "Web掲載状況", "次回見直し", "版履歴"], out)
    return send_bytes(data, f"監査用掲示事項一覧_{ref:%Y%m%d}.csv", "text/csv; charset=utf-8")
