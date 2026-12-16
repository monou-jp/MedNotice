# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""ダッシュボード・掲示事項台帳・版管理・改定ワークフロー・差し替え作業。"""
import difflib
import html

from bottle import request, abort, response

from . import services, markup, pdf, files
from .auth import require, audit
from .models import (
    db, now, today, Item, ItemVersion, ItemBasis, BasisMaster, Department, Location, ItemLocation,
    Posting, WebTarget, WebPosting, Task, FileAsset, Setting, AuditLog,
)
from .services import parse_date, ItemStatus, ALERT_GROUPS
from .web import app, render, form, form_bool, form_int, form_list, form_ids, query_int, go, send_bytes


def get_or_404(model, pk):
    obj = model.get_or_none(model.id == pk)
    if obj is None:
        abort(404, "見つかりません。")
    return obj


def safe_date(name):
    try:
        return parse_date(form(name))
    except ValueError as e:
        raise ValueError(str(e))


# ---------------------------------------------------------------- ダッシュボード

@app.get("/")
@require("viewer")
def dashboard():
    data = services.dashboard_data()
    return render("dashboard.html", groups=ALERT_GROUPS, **data)


# ---------------------------------------------------------------- 台帳

@app.get("/items")
@require("viewer")
def items_list():
    services.promote_due_versions()
    q = request.query
    sts = services.all_statuses(include_inactive=q.get("inactive") == "1")
    cat, dep, lv, kw = q.getunicode("cat") or "", q.getunicode("dep") or "", q.get("lv") or "", (q.getunicode("q") or "").strip()
    alert = q.get("alert") or ""
    if cat:
        sts = [s for s in sts if s.item.category == cat]
    if dep:
        sts = [s for s in sts if s.item.department_id and str(s.item.department_id) == dep]
    if lv:
        sts = [s for s in sts if s.level == lv]
    if alert:
        sts = [s for s in sts if any(a[1] == alert for a in s.alerts)]
    if kw:
        sts = [s for s in sts if kw in s.item.name or kw in s.item.code
               or (s.current and kw in (s.current.title + s.current.body))]
    return render("items.html", statuses=sts, depts=Department.select().order_by(Department.sort_order),
                  f=dict(cat=cat, dep=dep, lv=lv, q=kw, alert=alert, inactive=q.get("inactive") or ""),
                  groups=ALERT_GROUPS)


def _item_form_ctx(item=None):
    return dict(
        item=item,
        depts=Department.select().where(Department.active == True).order_by(Department.sort_order),  # noqa
        bases=BasisMaster.select().order_by(BasisMaster.lineage_code, BasisMaster.valid_from),
        linked={b.id for b in item.bases()} if item else set(),
        default_review=Setting.get_int("default_review_months", 12),
    )


def _save_item(item):
    code, name = form("code"), form("name")
    if not code or not name:
        raise ValueError("コードと名称は必須です。")
    code = services.validate_item_code(code)
    dup = Item.get_or_none((Item.code == code) & (Item.id != (item.id if item else 0)))
    if dup:
        raise ValueError(f"コード {code} は既に使われています。")
    data = dict(
        code=code, name=name, category=form("category"), description=form("description"),
        department=form_int("department") or None, requires_onsite=form_bool("requires_onsite"),
        requires_web=form_bool("requires_web"), volatile=form_bool("volatile"),
        review_months=form_int("review_months", 12), next_review_date=safe_date("next_review_date"),
        sort_order=form_int("sort_order"), web_anchor=form("web_anchor"), updated_at=now(),
    )
    with db.atomic():
        if item is None:
            item = Item.create(**data)
        else:
            for k, v in data.items():
                setattr(item, k, v)
            item.save()
        ItemBasis.delete().where(ItemBasis.item == item).execute()
        for bid in form_ids("bases"):
            if BasisMaster.get_or_none(BasisMaster.id == bid):
                ItemBasis.get_or_create(item=item, basis=bid)
    return item


@app.get("/items/new")
@require("editor")
def item_new():
    return render("item_form.html", **_item_form_ctx())


@app.post("/items/new")
@require("editor")
def item_create():
    try:
        it = _save_item(None)
    except ValueError as e:
        go("/items/new", str(e), "danger")
    audit("create", "item", it.id, f"掲示事項を登録: {it.code} {it.name}")
    go(f"/items/{it.id}", "掲示事項を登録しました。続けて掲示内容（第1版）を作成してください。")


@app.get("/items/<iid:int>")
@require("viewer")
def item_detail(iid):
    services.promote_due_versions()
    it = get_or_404(Item, iid)
    st = ItemStatus(it)
    audit("view", "item", it.id, f"掲示事項を閲覧: {it.code}")
    linked_locs = {l.location_id for l in it.location_links}
    postings = (Posting.select().where(Posting.item == it)
                .order_by(Posting.posted_on.desc(), Posting.id.desc()))
    web_postings = (WebPosting.select().join(WebTarget).where(WebTarget.item == it)
                    .order_by(WebPosting.published_on.desc()))
    tasks = Task.select().where(Task.item == it).order_by(Task.status, Task.due_date.desc()).limit(50)
    logs = (AuditLog.select().where((AuditLog.target_type.in_(["item", "version"]))
                                    & (AuditLog.summary.contains(it.code)) & (AuditLog.action.not_in(["view", "export"])))
            .order_by(AuditLog.ts.desc()).limit(30))
    return render("item_detail.html", item=it, st=st,
                  versions=it.versions.order_by(ItemVersion.version_no.desc()),
                  locations=Location.select().where(Location.active == True)  # noqa
                  .order_by(Location.sort_order, Location.code),
                  linked_locs=linked_locs, postings=postings, web_postings=web_postings, tasks=tasks,
                  logs=logs, cur_html=markup.to_html(st.current.body) if st.current else "")


@app.get("/items/<iid:int>/edit")
@require("editor")
def item_edit(iid):
    return render("item_form.html", **_item_form_ctx(get_or_404(Item, iid)))


@app.post("/items/<iid:int>/edit")
@require("editor")
def item_update(iid):
    it = get_or_404(Item, iid)
    try:
        _save_item(it)
    except ValueError as e:
        go(f"/items/{iid}/edit", str(e), "danger")
    audit("update", "item", it.id, f"掲示事項を更新: {it.code} {it.name}")
    go(f"/items/{iid}", "更新しました。")


@app.post("/items/<iid:int>/retire")
@require("approver")
def item_retire(iid):
    it = get_or_404(Item, iid)
    if it.active:
        it.active = False
        it.retired_at = today()
        it.save()
        n = services.create_remove_tasks(it, reason="掲示事項の廃止")
        Task.update(status="cancelled", note="事項の廃止により取消").where(
            (Task.item == it) & (Task.status == "open") & (Task.kind != "remove")).execute()
        for t in it.web_targets:
            if services.current_web_posting(t):
                Task.create(kind="remove", item=it, web_target=t, due_date=today(), note="掲示事項の廃止")
                n += 1
        audit("retire", "item", it.id, f"掲示事項を廃止: {it.code} {it.name}（撤去作業 {n} 件）")
        go(f"/items/{iid}", f"廃止しました。撤去作業を {n} 件作成しました。")
    else:
        it.active = True
        it.retired_at = None
        it.save()
        Task.update(status="cancelled", note="事項の再開により取消").where(
            (Task.item == it) & (Task.status == "open") & (Task.kind == "remove")).execute()
        audit("reactivate", "item", it.id, f"掲示事項を再開: {it.code}")
        go(f"/items/{iid}", "有効に戻しました。")


@app.post("/items/<iid:int>/locations")
@require("editor")
def item_locations(iid):
    it = get_or_404(Item, iid)
    selected = {x for x in form_ids("locations") if Location.get_or_none(Location.id == x)}
    current = {l.location_id: l for l in it.location_links}
    added = removed = 0
    with db.atomic():
        for lid in selected - set(current):
            ItemLocation.create(item=it, location=lid)
            v = it.current_version
            if v and it.requires_onsite:
                Task.create(kind="onsite", item=it, version=v, location=lid, due_date=today(),
                            note="掲示場所の追加")
            added += 1
        for lid in set(current) - selected:
            loc = current[lid].location
            current[lid].delete_instance()
            services.create_remove_tasks(it, loc, reason="掲示場所の割当解除")
            Task.update(status="cancelled", note="掲示場所の割当解除").where(
                (Task.item == it) & (Task.location == lid) & (Task.status == "open")
                & (Task.kind == "onsite")).execute()
            removed += 1
    audit("update", "item", it.id, f"掲示場所の割当を変更: {it.code}（追加{added}・解除{removed}）")
    go(f"/items/{iid}#onsite", f"掲示場所を更新しました（追加 {added}・解除 {removed}）。追加分は掲示作業が作成されています。")


# ---------------------------------------------------------------- 版

@app.get("/items/<iid:int>/versions/new")
@require("editor")
def version_new(iid):
    it = get_or_404(Item, iid)
    base = it.current_version or it.versions.order_by(ItemVersion.version_no.desc()).first()
    return render("version_form.html", item=it, v=None, base=base, layouts=pdf.LAYOUTS)


def _save_version(it, v):
    title = form("title")
    if not title:
        raise ValueError("掲示見出しは必須です。")
    eff, vu = safe_date("effective_from"), safe_date("valid_until")
    if eff and vu and vu < eff:
        raise ValueError("掲示期限が適用開始日より前になっています。")
    if v is None:
        v = services.create_version(it, request.user, title, form("body"), form("change_summary"),
                                    eff, vu, form("pdf_layout") or "A4P")
        # 前の版の添付を引き継ぐ
        if form_bool("copy_files") and form_int("base_id"):
            base = ItemVersion.get_or_none(ItemVersion.id == form_int("base_id"))
            if base:
                for f in base.files():
                    try:
                        files.save_bytes(files.path_of(f).read_bytes(), f.original_name, "version",
                                         v.id, request.user)
                    except Exception:
                        pass
    else:
        v.title, v.body, v.change_summary = title, form("body"), form("change_summary")
        v.effective_from, v.valid_until, v.pdf_layout = eff, vu, form("pdf_layout") or "A4P"
        v.save()
    files.save_uploads(request.files.getall("files"), "version", v.id, request.user)
    return v


@app.post("/items/<iid:int>/versions/new")
@require("editor")
def version_create(iid):
    it = get_or_404(Item, iid)
    try:
        v = _save_version(it, None)
    except (ValueError, files.UploadError) as e:
        go(f"/items/{iid}/versions/new", str(e), "danger")
    audit("create", "version", v.id, f"版を作成: {it.code} {v.label}")
    if form("action") == "submit":
        services.submit_version(v, request.user)
        audit("submit", "version", v.id, f"改定申請: {it.code} {v.label}")
        go(f"/versions/{v.id}", "作成して承認申請しました。")
    go(f"/versions/{v.id}", "下書きとして保存しました。")


@app.get("/versions/<vid:int>")
@require("viewer")
def version_detail(vid):
    v = get_or_404(ItemVersion, vid)
    audit("view", "version", v.id, f"版を閲覧: {v.item.code} {v.label}")
    prev = (ItemVersion.select().where((ItemVersion.item == v.item) & (ItemVersion.version_no < v.version_no)
                                       & (ItemVersion.status.in_(["current", "superseded"])))
            .order_by(ItemVersion.version_no.desc()).first())
    diff = None
    if prev:
        a, b = markup.to_plain(prev.body).splitlines(), markup.to_plain(v.body).splitlines()
        if prev.title != v.title:
            a, b = ["【見出し】" + prev.title] + a, ["【見出し】" + v.title] + b
        diff = list(difflib.ndiff(a, b))
        diff = [l for l in diff if not l.startswith("?")]
    postings = Posting.select().where(Posting.version == v).order_by(Posting.posted_on)
    web_postings = WebPosting.select().where(WebPosting.version == v).order_by(WebPosting.published_on)
    return render("version_detail.html", v=v, item=v.item, prev=prev, diff=diff,
                  body_html=markup.to_html(v.body), postings=postings, web_postings=web_postings,
                  layouts=pdf.LAYOUTS)


@app.get("/versions/<vid:int>/edit")
@require("editor")
def version_edit(vid):
    v = get_or_404(ItemVersion, vid)
    if v.status not in ("draft", "rejected"):
        go(f"/versions/{vid}", "承認申請後の版は編集できません。新しい版を作成してください。", "warning")
    return render("version_form.html", item=v.item, v=v, base=None, layouts=pdf.LAYOUTS)


@app.post("/versions/<vid:int>/edit")
@require("editor")
def version_update(vid):
    v = get_or_404(ItemVersion, vid)
    if v.status not in ("draft", "rejected"):
        go(f"/versions/{vid}", "この版は編集できません。", "danger")
    try:
        _save_version(v.item, v)
    except (ValueError, files.UploadError) as e:
        go(f"/versions/{vid}/edit", str(e), "danger")
    audit("update", "version", v.id, f"版を編集: {v.item.code} {v.label}")
    if form("action") == "submit":
        services.submit_version(v, request.user)
        audit("submit", "version", v.id, f"改定申請: {v.item.code} {v.label}")
        go(f"/versions/{vid}", "保存して承認申請しました。")
    go(f"/versions/{vid}", "保存しました。")


@app.post("/versions/<vid:int>/submit")
@require("editor")
def version_submit(vid):
    v = get_or_404(ItemVersion, vid)
    try:
        services.submit_version(v, request.user)
    except ValueError as e:
        go(f"/versions/{vid}", str(e), "danger")
    audit("submit", "version", v.id, f"改定申請: {v.item.code} {v.label}")
    go(f"/versions/{vid}", "承認申請しました。")


@app.post("/versions/<vid:int>/approve")
@require("approver")
def version_approve(vid):
    v = get_or_404(ItemVersion, vid)
    if Setting.get_bool("forbid_self_approval") and request.user.id in (v.created_by_id, v.submitted_by_id):
        go(f"/versions/{vid}", "自分が作成・申請した版は承認できない設定です。別の承認者に依頼してください。", "danger")
    try:
        services.approve_version(v, request.user, safe_date("effective_from"), form("comment"))
    except ValueError as e:
        go(f"/versions/{vid}", str(e), "danger")
    n = Task.select().where((Task.version == v) & (Task.status == "open")).count()
    audit("approve", "version", v.id, f"承認: {v.item.code} {v.label}（適用 {v.effective_from}、差し替え作業 {n} 件）")
    go(f"/versions/{vid}", f"承認しました。差し替え作業を {n} 件作成しました。")


@app.post("/versions/<vid:int>/reject")
@require("approver")
def version_reject(vid):
    v = get_or_404(ItemVersion, vid)
    if not form("comment"):
        go(f"/versions/{vid}", "差戻し理由を入力してください。", "danger")
    try:
        services.reject_version(v, request.user, form("comment"))
    except ValueError as e:
        go(f"/versions/{vid}", str(e), "danger")
    audit("reject", "version", v.id, f"差戻し: {v.item.code} {v.label}（{form('comment')}）")
    go(f"/versions/{vid}", "差戻しました。")


@app.post("/versions/<vid:int>/withdraw")
@require("editor")
def version_withdraw(vid):
    v = get_or_404(ItemVersion, vid)
    if v.status not in ("draft", "pending", "rejected", "approved"):
        go(f"/versions/{vid}", "この版は取下げできません。", "danger")
    if v.status == "approved":
        if not request.user.has_role("approver"):
            go(f"/versions/{vid}", "承認済の版の取下げは承認者のみ可能です。", "danger")
        Task.update(status="cancelled", note="版の取下げ").where(
            (Task.version == v) & (Task.status == "open")).execute()
    v.status = "withdrawn"
    v.save()
    audit("withdraw", "version", v.id, f"取下げ: {v.item.code} {v.label}")
    go(f"/items/{v.item_id}", "取下げました。")


@app.post("/versions/<vid:int>/valid-until")
@require("editor")
def version_valid_until(vid):
    """現行版の掲示期限だけを延長・変更する（内容に変更がない場合の確認記録）。"""
    v = get_or_404(ItemVersion, vid)
    try:
        new = safe_date("valid_until")
    except ValueError as e:
        go(f"/versions/{vid}", str(e), "danger")
    old = v.valid_until
    v.valid_until = new
    v.save()
    audit("update", "version", v.id, f"掲示期限を変更: {v.item.code} {v.label} {old} → {new}（内容確認済）")
    go(f"/versions/{vid}", "掲示期限を更新しました。")


@app.post("/items/<iid:int>/reviewed")
@require("editor")
def item_reviewed(iid):
    """定期見直しの結果「変更なし」を記録し、次回見直し日を進める。"""
    it = get_or_404(Item, iid)
    months = it.review_months or Setting.get_int("default_review_months", 12)
    old = it.next_review_date
    it.next_review_date = services.add_months(today(), months)
    it.save()
    audit("review", "item", it.id,
          f"定期見直し（変更なし）: {it.code} 次回 {old} → {it.next_review_date}。{form('comment')}")
    go(f"/items/{iid}", f"見直し完了を記録しました。次回は {it.next_review_date:%Y/%m/%d} です。")


@app.get("/versions/<vid:int>/pdf")
@require("viewer")
def version_pdf(vid):
    v = get_or_404(ItemVersion, vid)
    lay = request.query.get("layout") or None
    data = pdf.build_posters([v], lay if lay in pdf.LAYOUTS else None)
    audit("export", "version", v.id, f"掲示PDFを出力: {v.item.code} {v.label}")
    response.content_type = "application/pdf"
    from urllib.parse import quote
    response.set_header("Content-Disposition",
                        f"inline; filename*=UTF-8''{quote(f'{v.item.code}_v{v.version_no}.pdf')}")
    return data


@app.get("/approvals")
@require("viewer")
def approvals():
    pending = ItemVersion.select().where(ItemVersion.status == "pending").order_by(ItemVersion.submitted_at)
    upcoming = ItemVersion.select().where(ItemVersion.status == "approved").order_by(ItemVersion.effective_from)
    drafts = ItemVersion.select().where(ItemVersion.status.in_(["draft", "rejected"])).order_by(ItemVersion.created_at.desc())
    return render("approvals.html", pending=pending, upcoming=upcoming, drafts=drafts)


# ---------------------------------------------------------------- 添付ファイル

@app.get("/files/<fid:int>")
@require("viewer")
def file_get(fid):
    f = get_or_404(FileAsset, fid)
    p = files.path_of(f)
    if not p.exists():
        abort(404, "ファイルが見つかりません。")
    audit("view", "file", f.id, f"添付を閲覧: {f.original_name}（{f.owner_type}:{f.owner_id}）")
    from bottle import static_file
    from urllib.parse import quote
    resp = static_file(p.name, root=str(p.parent), mimetype=f.mime)
    disp = "inline" if (f.is_image or f.is_pdf) else "attachment"
    resp.set_header("Content-Disposition", f"{disp}; filename*=UTF-8''{quote(f.original_name)}")
    resp.set_header("Cache-Control", "private, no-store")
    return resp


@app.post("/files/<fid:int>/delete")
@require("editor")
def file_delete(fid):
    f = get_or_404(FileAsset, fid)
    back = request.forms.get("back") or "/"
    if f.owner_type == "version":
        v = ItemVersion.get_or_none(ItemVersion.id == f.owner_id)
        if v and v.status not in ("draft", "rejected"):
            go(back, "承認申請後の版の添付は削除できません。", "danger")
    name = f.original_name
    files.delete_asset(f)
    audit("delete", "file", fid, f"添付を削除: {name}")
    go(back, "削除しました。")


# ---------------------------------------------------------------- 差し替え作業

@app.get("/tasks")
@require("viewer")
def tasks():
    q = request.query
    status = q.get("status") or "open"
    kind = q.get("kind") or ""
    loc = str(query_int("loc")) if query_int("loc") else ""
    sel = Task.select()
    if status != "all":
        sel = sel.where(Task.status == status)
    if kind:
        sel = sel.where(Task.kind == kind)
    if loc:
        sel = sel.where(Task.location == int(loc))
    sel = sel.order_by(Task.due_date, Task.id).limit(500)
    return render("tasks.html", tasks=list(sel), f=dict(status=status, kind=kind, loc=loc),
                  locations=Location.select().order_by(Location.sort_order, Location.code),
                  require_photo=Setting.get_bool("require_photo_on_replace"))


@app.post("/tasks/<tid:int>/done")
@require("poster")
def task_done(tid):
    t = get_or_404(Task, tid)
    back = form("back") or "/tasks"
    if t.status != "open":
        go(back, "この作業は完了済みまたは取消済みです。", "warning")
    if (t.kind == "web" or (t.kind == "remove" and t.web_target_id)) and not request.user.has_role("editor"):
        go(back, "Web掲載の完了登録は編集権限が必要です。", "danger")
    uploads = [u for u in request.files.getall("photos") if u and u.raw_filename]
    if t.kind == "onsite" and Setting.get_bool("require_photo_on_replace") and not uploads:
        go(back, "掲示写真の添付が必須に設定されています。", "danger")
    try:
        on = safe_date("done_on") or today()
        if (t.kind in ("onsite", "web") and t.version_id and t.version.effective_from
                and on < t.version.effective_from):
            raise ValueError(f"{t.version.label}の適用日（{t.version.effective_from:%Y/%m/%d}）より前の日付では"
                             "完了登録できません。適用日以降に登録してください。")
        with db.atomic():
            posting = services.complete_task(t, request.user, on, form("note"))
            owner = ("posting", posting.id) if isinstance(posting, Posting) else ("task", t.id)
            files.save_uploads(uploads, owner[0], owner[1], request.user, images_only=True)
    except (ValueError, files.UploadError) as e:
        go(back, str(e), "danger")
    where = t.location.name if t.location_id else (t.web_target.url if t.web_target_id else "")
    audit("task_done", "task", t.id, f"{t.kind_label}完了: {t.item.code} {where}"
          + (f" {t.version.label}" if t.version_id else ""))
    go(back, "完了を記録しました。")


@app.post("/tasks/<tid:int>/cancel")
@require("editor")
def task_cancel(tid):
    t = get_or_404(Task, tid)
    t.status = "cancelled"
    t.note = form("note") or "手動で取消"
    t.done_by = request.user
    t.done_at = now()
    t.save()
    audit("task_cancel", "task", t.id, f"作業を取消: {t.item.code} {t.kind_label}")
    go(form("back") or "/tasks", "取消しました。")
