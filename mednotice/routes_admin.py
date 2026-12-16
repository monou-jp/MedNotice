# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""管理機能：設定・ユーザー・部署・CSV・バックアップ・監査ログ・API。"""
import hmac
import json
import secrets

from bottle import request, response, abort

from . import config, csvio, backup, services, webexport, demo
from .auth import require, audit, hash_password, password_problem, client_ip, revoke_sessions
from .models import (
    db, Setting, User, Department, AuditLog, Item, ROLES, ROLE_LABELS, today,
)
from .routes_items import get_or_404
from .web import app, render, form, form_bool, form_int, query_int, go, send_bytes


# ---------------------------------------------------------------- 設定

SETTING_FIELDS = [
    ("hospital_name", "病院名", "text", "掲示PDF・ホームページ書き出しに表示されます"),
    ("hospital_short", "病院名（略称）", "text", ""),
    ("web_base_url", "ホームページのURL", "text", "例: https://www.example-hospital.jp"),
    ("default_review_months", "定期見直し周期の初期値（月）", "number", "新規の掲示事項に設定される周期"),
    ("review_remind_days", "見直し期限の事前警告（日前）", "number", ""),
    ("expire_remind_days", "掲示期限の事前警告（日前）", "number", "料金・担当医表など"),
    ("inspection_interval_days", "掲示場所の点検周期の初期値（日）", "number", ""),
    ("require_photo_on_replace", "差し替え完了時に掲示写真を必須にする", "bool", ""),
    ("forbid_self_approval", "自分が作成・申請した版を承認できないようにする", "bool",
     "承認者が2人以上いる場合に、作成者と承認者を分ける運用（職務分掌）を徹底できます"),
    ("url_check_enabled", "掲載先URLの点検を有効にする", "bool",
     "院内ネットワークから外部に出られない場合はオフのままにしてください。オフの間は外部に一切アクセスしません"),
    ("url_check_proxy", "URL点検に使うプロキシ", "text", "例: http://proxy.hospital.local:8080（空欄で直接接続）"),
    ("url_check_timeout", "URL点検のタイムアウト（秒）", "number", ""),
    ("smtp_host", "リマインド送信用 院内SMTPサーバ", "text", "空欄ならメール送信しません（画面表示のみ）"),
    ("smtp_port", "SMTPポート", "number", ""),
    ("smtp_from", "送信元アドレス", "text", ""),
    ("remind_to", "リマインド宛先（カンマ区切り）", "text", ""),
]


@app.get("/admin/settings")
@require("admin")
def settings_form():
    vals = {k: Setting.get_value(k) for k, *_ in SETTING_FIELDS}
    from . import pdf
    pdf.font_name()
    return render("settings.html", fields=SETTING_FIELDS, vals=vals,
                  api_token=Setting.get_value("api_token"), font_info=pdf.FONT_INFO)


@app.post("/admin/settings")
@require("admin")
def settings_post():
    changed = []
    for k, label, typ, _ in SETTING_FIELDS:
        new = ("1" if form_bool(k) else "0") if typ == "bool" else form(k)
        if typ == "number" and new and not new.isdigit():
            go("/admin/settings", f"「{label}」は数字で入力してください。", "danger")
        if new != Setting.get_value(k):
            Setting.set_value(k, new)
            changed.append(label)
    audit("update", "settings", "", "設定を変更: " + ("、".join(changed) or "変更なし"))
    go("/admin/settings", "設定を保存しました。")


@app.post("/admin/api-token")
@require("admin")
def api_token_regen():
    if form("disable") == "1":
        Setting.set_value("api_token", "")
        audit("update", "settings", "", "APIトークンを無効化")
        go("/admin/settings", "APIを無効にしました。")
    Setting.set_value("api_token", secrets.token_urlsafe(32))
    audit("update", "settings", "", "APIトークンを再発行")
    go("/admin/settings", "APIトークンを発行しました。")


@app.post("/admin/remind")
@require("admin")
def remind_send():
    try:
        ok, msg = services.send_reminder_mail()
    except Exception as e:
        ok, msg = False, f"送信に失敗しました: {e}"
    audit("remind", "system", "", msg)
    go("/admin/settings", msg, "success" if ok else "warning")


@app.get("/admin/remind.txt")
@require("viewer")
def remind_text():
    response.content_type = "text/plain; charset=utf-8"
    return services.reminder_text()


# ---------------------------------------------------------------- ユーザー

@app.get("/admin/users")
@require("admin")
def users():
    audit("view", "user", "", "ユーザー一覧を閲覧")
    return render("users.html", users=User.select().order_by(User.active.desc(), User.username),
                  depts=Department.select().order_by(Department.sort_order))


@app.get("/admin/users/<uid:int>")
@require("admin")
def user_edit(uid):
    u = get_or_404(User, uid)
    audit("view", "user", u.id, f"ユーザー情報を閲覧: {u.username}")
    return render("user_form.html", u=u, depts=Department.select().order_by(Department.sort_order))


@app.get("/admin/users/new")
@require("admin")
def user_new():
    return render("user_form.html", u=None, depts=Department.select().order_by(Department.sort_order))


@app.post("/admin/users/new")
@require("admin")
def user_create():
    un, name = form("username"), form("display_name")
    pw = request.forms.getunicode("password") or ""
    if not un or not name:
        go("/admin/users/new", "ログインIDと氏名は必須です。", "danger")
    if User.get_or_none(User.username == un):
        go("/admin/users/new", "そのログインIDは使われています。", "danger")
    prob = password_problem(pw)
    if prob:
        go("/admin/users/new", prob, "danger")
    role = form("role") if form("role") in ROLE_LABELS else "viewer"
    u = User.create(username=un, display_name=name, role=role, department=_dept_or_none(),
                    email=form("email"), password_hash=hash_password(pw), must_change_password=True)
    audit("create", "user", u.id, f"ユーザーを登録: {un}（{ROLE_LABELS[role]}）")
    go("/admin/users", "登録しました。初回ログイン時にパスワード変更を求めます。")


@app.post("/admin/users/<uid:int>")
@require("admin")
def user_update(uid):
    u = get_or_404(User, uid)
    role = form("role") if form("role") in ROLE_LABELS else u.role
    active = form_bool("active")
    if u.id == request.user.id and (role != "admin" or not active):
        go(f"/admin/users/{uid}", "自分自身の管理者権限・有効状態は変更できません。", "danger")
    before = f"{u.role}/{u.active}"
    u.display_name = form("display_name") or u.display_name
    u.role, u.active = role, active
    u.department = _dept_or_none()
    u.email = form("email")
    pw = request.forms.getunicode("password") or ""
    if pw:
        prob = password_problem(pw)
        if prob:
            go(f"/admin/users/{uid}", prob, "danger")
        u.password_hash = hash_password(pw)
        u.must_change_password = True
    if form_bool("unlock"):
        u.failed_count, u.locked_until = 0, None
    u.save()
    if pw or not u.active:
        revoke_sessions(u)  # パスワード再設定・無効化したユーザーのログイン中セッションを切る
    audit("update", "user", u.id, f"ユーザーを更新: {u.username}（{before} → {u.role}/{u.active}"
          + ("、パスワード再設定" if pw else "") + "）")
    go("/admin/users", "更新しました。")


def _dept_or_none():
    did = form_int("department")
    return did if did and Department.get_or_none(Department.id == did) else None


# ---------------------------------------------------------------- 部署

@app.get("/admin/departments")
@require("admin")
def departments():
    return render("departments.html", depts=Department.select().order_by(Department.sort_order, Department.id))


@app.post("/admin/departments")
@require("admin")
def departments_post():
    if form("new_name"):
        Department.get_or_create(name=form("new_name"), defaults={"sort_order": form_int("new_sort")})
        audit("create", "department", "", f"部署を追加: {form('new_name')}")
    for d in Department.select():
        n = form(f"name_{d.id}")
        if n:
            if n != d.name and Department.get_or_none((Department.name == n) & (Department.id != d.id)):
                go("/admin/departments", f"部署名「{n}」は既にあります。", "danger")
            d.name = n
            d.sort_order = form_int(f"sort_{d.id}", d.sort_order)
            d.active = form_bool(f"active_{d.id}")
            d.save()
    go("/admin/departments", "保存しました。")


# ---------------------------------------------------------------- CSV

EXPORTS = {
    "items": ("掲示事項台帳", csvio.export_items, "editor"),
    "basis": ("根拠マスタ", csvio.export_basis, "viewer"),
    "locations": ("掲示場所", csvio.export_locations, "viewer"),
    "postings": ("院内掲示の履歴", csvio.export_postings, "viewer"),
    "webpostings": ("Web掲載の履歴", csvio.export_web_postings, "viewer"),
    "users": ("ユーザー一覧", csvio.export_users, "admin"),
    "audit": ("操作ログ", csvio.export_audit, "admin"),
}


@app.get("/admin/csv")
@require("editor")
def csv_page():
    return render("csv.html", exports=EXPORTS)


@app.get("/admin/csv/export/<kind>")
@require("viewer")
def csv_export(kind):
    if kind not in EXPORTS:
        abort(404)
    label, fn, role = EXPORTS[kind]
    if not request.user.has_role(role):
        abort(403, "この出力には権限が必要です。")
    audit("export", "csv", kind, f"CSV出力: {label}")
    return send_bytes(fn(), f"{label}_{today():%Y%m%d}.csv", "text/csv; charset=utf-8")


@app.get("/admin/csv/template/<kind>")
@require("editor")
def csv_template(kind):
    if kind not in csvio.TEMPLATES:
        abort(404)
    return send_bytes(csvio.template_csv(kind), f"取込テンプレート_{kind}.csv", "text/csv; charset=utf-8")


@app.post("/admin/csv/import")
@require("editor")
def csv_import():
    kind = form("kind")
    up = request.files.get("file")
    if not up or kind not in ("items", "basis", "locations"):
        go("/admin/csv", "種類とファイルを選択してください。", "danger")
    data = up.file.read()
    if kind == "items":
        res = csvio.import_items(data, request.user)
    elif kind == "basis":
        res = csvio.import_basis(data)
    else:
        res = csvio.import_locations(data)
    audit("import", "csv", kind, f"CSV取込（{kind}）: {res}")
    msg = f"取込みました：{res}"
    if res.errors:
        msg += "　" + " / ".join(res.errors[:10]) + (" …" if len(res.errors) > 10 else "")
    go("/admin/csv", msg, "warning" if res.errors else "success")


# ---------------------------------------------------------------- バックアップ

@app.get("/admin/backup")
@require("admin")
def backup_page():
    return render("backup.html", backups=backup.list_backups(), backup_dir=config.BACKUP_DIR)


@app.get("/admin/backup/download")
@require("admin")
def backup_download():
    data = backup.create_backup_bytes()
    audit("backup", "system", "", "バックアップをダウンロード")
    return send_bytes(data, f"mednotice-backup-{today():%Y%m%d}.zip", "application/zip")


@app.post("/admin/backup/create")
@require("admin")
def backup_create():
    p = backup.create_backup_file()
    audit("backup", "system", "", f"サーバ上にバックアップを作成: {p.name}")
    go("/admin/backup", f"{p.name} を作成しました。")


@app.get("/admin/backup/file/<name>")
@require("admin")
def backup_file(name):
    p = config.BACKUP_DIR / name
    if not name.startswith("mednotice-backup-") or "/" in name or "\\" in name or not p.exists():
        abort(404)
    audit("backup", "system", "", f"バックアップを取得: {name}")
    return send_bytes(p.read_bytes(), name, "application/zip")


@app.post("/admin/backup/restore")
@require("admin")
def backup_restore():
    if config.DEMO_MODE:
        go("/admin/backup", "デモモードでは復元できません。", "warning")
    if form("confirm") != "復元する":
        go("/admin/backup", "確認欄に「復元する」と入力してください。", "danger")
    up = request.files.get("file")
    if not up:
        go("/admin/backup", "ファイルを選択してください。", "danger")
    try:
        manifest, safety = backup.restore_backup_bytes(up.file.read())
    except Exception as e:
        go("/admin/backup", f"復元できませんでした: {e}", "danger")
    go("/login", f"復元しました（{manifest.get('created_at')} 作成）。復元前の状態は {safety.name} に保存しています。"
                 "再度ログインしてください。")


@app.post("/admin/demo-reset")
@require("admin")
def demo_reset():
    if not config.DEMO_MODE:
        go("/", "デモモードではないため実行できません。", "danger")
    demo.reset()
    go("/login", "デモデータを初期状態に戻しました。")


# ---------------------------------------------------------------- 監査ログ

@app.get("/admin/audit-log")
@require("admin")
def audit_log():
    q = request.query
    page = max(1, query_int("page", 1))
    sel = AuditLog.select()
    if q.get("action"):
        sel = sel.where(AuditLog.action == q.get("action"))
    if q.getunicode("user"):
        sel = sel.where(AuditLog.username == q.getunicode("user"))
    if q.getunicode("q"):
        sel = sel.where(AuditLog.summary.contains(q.getunicode("q")))
    if q.get("views") != "1" and not q.get("action"):
        sel = sel.where(AuditLog.action != "view")
    total = sel.count()
    rows = sel.order_by(AuditLog.ts.desc()).paginate(page, 100)
    actions = [a.action for a in AuditLog.select(AuditLog.action).distinct().order_by(AuditLog.action)]
    audit("view", "audit_log", "", "操作ログを閲覧")
    return render("audit_log.html", rows=rows, total=total, page=page, actions=actions,
                  f=dict(action=q.get("action") or "", user=q.getunicode("user") or "",
                         q=q.getunicode("q") or "", views=q.get("views") or ""))


# ---------------------------------------------------------------- API（他システム連携）

def _api_auth():
    token = Setting.get_value("api_token")
    # トークンは Authorization ヘッダーのみで受け付ける（URL に載せるとアクセスログ等に残るため）
    auth_h = request.headers.get("Authorization", "")
    sent = auth_h[7:].strip() if auth_h[:7].lower() == "bearer " else ""
    if not token or not sent or not hmac.compare_digest(token.encode(), sent.encode()):
        AuditLog.create(action="api_denied", target_type="api", summary=f"APIトークン不正: {request.method} {request.path}",
                        ip=client_ip())
        abort(401, "APIトークンが不正です。")


def _json(data):
    response.content_type = "application/json; charset=utf-8"
    return json.dumps(data, ensure_ascii=False, default=str)


@app.get("/api/v1/status")
def api_status():
    """掲示事項ごとの状況（他システムのダッシュボード連携用）。"""
    _api_auth()
    out = []
    for s in services.all_statuses():
        cur = s.current
        out.append({
            "code": s.item.code, "name": s.item.name, "category": s.item.category,
            "level": s.level, "current_version": cur.version_no if cur else None,
            "requires_onsite": s.item.requires_onsite, "requires_web": s.item.requires_web,
            "onsite": s.onsite_summary[1], "web": s.web_summary[1],
            "next_review_date": s.item.next_review_date,
            "alerts": [{"level": a[0], "code": a[1], "message": a[2]} for a in s.alerts],
        })
    AuditLog.create(action="api", target_type="api", summary="GET /api/v1/status", ip=client_ip())
    return _json({"hospital": Setting.get_value("hospital_name"), "date": today(), "items": out})


@app.get("/api/v1/web-items")
def api_web_items():
    """ホームページ側（CMS等）から現行版の掲載内容を取得する。"""
    _api_auth()
    out = []
    for it, v in webexport.export_items():
        out.append({"code": it.code, "anchor": it.anchor, "title": v.title, "version": v.version_no,
                    "marker": v.marker, "effective_from": v.effective_from, "valid_until": v.valid_until,
                    "html": webexport.item_fragment(it, v)})
    AuditLog.create(action="api", target_type="api", summary="GET /api/v1/web-items", ip=client_ip())
    return _json({"items": out})


@app.post("/api/v1/basis/import")
def api_basis_import():
    """施設基準・届出管理システム等から、掲示物の要件（根拠マスタ）をCSVで受け取る。
    本文は根拠マスタCSVと同じ形式。curl --data-binary @basis.csv で送信できる。"""
    _api_auth()
    res = csvio.import_basis(request.body.read(), source=request.query.get("source") or "API")
    AuditLog.create(action="import", target_type="api", summary=f"API 根拠マスタ取込: {res}",
                    ip=client_ip())
    return _json({"created": res.created, "updated": res.updated, "errors": res.errors})
