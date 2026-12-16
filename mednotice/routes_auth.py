# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""ログイン・初期セットアップ・パスワード変更。"""
import datetime as dt

from bottle import request

from . import auth, config
from .auth import require, audit, hash_password, verify_password, password_problem
from .models import db, User, Department, Location, Setting, now
from .web import app, render, form, form_bool, go, flash, setup_required


@app.get("/login")
def login_form():
    if setup_required():
        go("/setup")
    if request.user:
        go("/")
    from .demo import DEMO_USERS, DEMO_PASSWORD
    return render("login.html", next=request.query.getunicode("next") or "",
                  demo_users=DEMO_USERS if config.DEMO_MODE else [], demo_password=DEMO_PASSWORD)


@app.post("/login")
def login_post():
    username = form("username")
    password = request.forms.getunicode("password") or ""
    nxt = form("next")
    u = User.get_or_none(User.username == username)
    if u and u.locked_until and u.locked_until > now():
        audit("login_locked", "user", u.id, f"ロック中のログイン試行: {username}", user=u)
        go("/login", "一定回数ログインに失敗したため、しばらくロックされています。", "danger")
    ok = verify_password(password, u.password_hash) if u else auth.verify_dummy(password)
    if not u or not u.active or not ok:
        if u:
            u.failed_count += 1
            if u.failed_count >= config.LOGIN_MAX_FAILS:
                u.locked_until = now() + dt.timedelta(minutes=config.LOGIN_LOCK_MINUTES)
            u.save()
        audit("login_failed", "user", u.id if u else "", f"ログイン失敗: {username}", user=u)
        go("/login", "ログインIDまたはパスワードが違います。", "danger")
    auth.login_user(u)
    audit("login", "user", u.id, "ログイン", user=u)
    nxt = auth.safe_next(nxt)
    if nxt:
        from bottle import redirect
        redirect(nxt)
    go("/")


@app.post("/logout")
def logout():
    # GET でのログアウトは外部サイトからの強制ログアウト（CSRF）に使えるため POST のみ
    if request.user:
        auth.check_csrf()
        audit("logout", "user", request.user.id, "ログアウト")
    auth.logout_current()
    go("/login", "ログアウトしました。")


@app.get("/logout")
def logout_get():
    go("/" if request.user else "/login")


@app.get("/account/password")
@require("viewer")
def pw_form():
    return render("password.html")


@app.post("/account/password")
@require("viewer")
def pw_post():
    u = request.user
    cur = request.forms.getunicode("current") or ""
    new = request.forms.getunicode("new") or ""
    new2 = request.forms.getunicode("new2") or ""
    if not verify_password(cur, u.password_hash):
        go("/account/password", "現在のパスワードが違います。", "danger")
    if new != new2:
        go("/account/password", "新しいパスワードが一致しません。", "danger")
    prob = password_problem(new)
    if prob:
        go("/account/password", prob, "danger")
    u.password_hash = hash_password(new)
    u.must_change_password = False
    u.save()
    auth.revoke_sessions(u, keep_current=True)  # 他の端末のログインは無効にする
    audit("password_change", "user", u.id, "パスワード変更")
    go("/", "パスワードを変更しました。")


# ---------------------------------------------------------------- 初期セットアップ

DEFAULT_LOCATIONS = [
    ("L-01", "正面玄関", "共用"), ("L-02", "総合受付", "外来"), ("L-03", "外来待合", "外来"),
    ("L-04", "会計窓口", "外来"), ("L-05", "病棟デイルーム", "病棟"),
]
DEFAULT_DEPTS = ["医事課", "総務課", "看護部", "薬剤部", "栄養管理科", "医療安全管理室"]


@app.get("/setup")
def setup_form():
    if not setup_required():
        go("/")
    return render("setup.html", default_depts="\n".join(DEFAULT_DEPTS),
                  default_locs="\n".join(f"{c},{n},{a}" for c, n, a in DEFAULT_LOCATIONS))


@app.post("/setup")
def setup_post():
    if not setup_required():
        go("/")
    hosp = form("hospital_name")
    username, name = form("username"), form("display_name")
    pw, pw2 = request.forms.getunicode("password") or "", request.forms.getunicode("password2") or ""
    if not (hosp and username and name):
        go("/setup", "病院名・管理者ID・氏名は必須です。", "danger")
    if pw != pw2:
        go("/setup", "パスワードが一致しません。", "danger")
    prob = password_problem(pw)
    if prob:
        go("/setup", prob, "danger")
    with db.atomic():
        Setting.set_value("hospital_name", hosp)
        Setting.set_value("web_base_url", form("web_base_url"))
        Setting.set_value("url_check_enabled", "1" if form_bool("url_check_enabled") else "0")
        for i, n in enumerate(filter(None, [x.strip() for x in form("departments").splitlines()])):
            Department.get_or_create(name=n, defaults={"sort_order": i})
        for i, line in enumerate(filter(None, [x.strip() for x in form("locations").splitlines()])):
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and not Location.get_or_none(Location.code == parts[0]):
                Location.create(code=parts[0], name=parts[1], area=parts[2] if len(parts) > 2 else "",
                                sort_order=i)
        u = User.create(username=username, display_name=name, role="admin", password_hash=hash_password(pw))
        if form_bool("load_samples"):
            from .demo import load_sample_basis
            load_sample_basis()
        Setting.set_value("setup_done", "1")
    audit("setup", "system", "", f"初期セットアップ（病院名: {hosp}）", user=u)
    auth.login_user(u)
    go("/", "初期設定が完了しました。根拠マスタ・掲示事項の登録から始めてください。")
