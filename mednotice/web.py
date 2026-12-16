# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""Bottle アプリ本体・テンプレート・共通処理。"""
import datetime as dt
import json
from urllib.parse import quote, unquote

import bottle
from bottle import Bottle, request, response, redirect, static_file, HTTPError
from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import config, auth, __version__
from .models import (
    db, Setting, User, ROLES, ROLE_LABELS, VERSION_STATUS, ITEM_CATEGORIES, BASIS_CATEGORIES,
    INSPECTION_RESULTS, today,
)

bottle.BaseRequest.MEMFILE_MAX = config.MAX_UPLOAD_MB * 1024 * 1024 + 1024 * 1024

app = Bottle()

env = Environment(
    loader=FileSystemLoader(str(config.BASE_DIR / "templates")),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True, lstrip_blocks=True,
)


def fmt_date(d, f="%Y/%m/%d"):
    if not d:
        return ""
    return d.strftime(f)


def fmt_dt(d):
    return d.strftime("%Y/%m/%d %H:%M") if d else ""


def fmt_size(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def safe_url(u):
    """リンク先に使える URL（http/https のみ）。javascript: 等は無効化する。"""
    u = (u or "").strip()
    return u if u.lower().startswith(("http://", "https://")) else "#"


env.filters.update(d=fmt_date, dtm=fmt_dt, size=fmt_size, safe_url=safe_url)
env.globals.update(
    url=auth.url, ROLES=ROLES, ROLE_LABELS=ROLE_LABELS, VERSION_STATUS=VERSION_STATUS,
    ITEM_CATEGORIES=ITEM_CATEGORIES, BASIS_CATEGORIES=BASIS_CATEGORIES,
    INSPECTION_RESULTS=INSPECTION_RESULTS, APP_VERSION=__version__, config=config,
)

LEVEL_CLASS = {"danger": "danger", "warning": "warning", "info": "info", "ok": "success", "na": "secondary"}
LEVEL_LABEL = {"danger": "要対応", "warning": "注意", "info": "お知らせ", "ok": "適正", "na": "対象外"}
env.globals.update(LEVEL_CLASS=LEVEL_CLASS, LEVEL_LABEL=LEVEL_LABEL)


# ---------------------------------------------------------------- フラッシュメッセージ

FLASH_COOKIE = "mn_flash"


def flash(msg, level="success"):
    cur = request.environ.setdefault("mn.flash_out", [])
    cur.append([level, msg])
    response.set_cookie(FLASH_COOKIE, quote(json.dumps(cur, ensure_ascii=False)),
                        path=config.URL_PREFIX or "/", httponly=True, samesite="lax")


def pop_flashes():
    raw = request.get_cookie(FLASH_COOKIE)
    if not raw:
        return []
    response.delete_cookie(FLASH_COOKIE, path=config.URL_PREFIX or "/")
    try:
        return json.loads(unquote(raw))
    except Exception:
        return []


def go(path, msg=None, level="success"):
    if msg:
        flash(msg, level)
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        path = "/"
    redirect(auth.url(path))


# ---------------------------------------------------------------- 描画

def render(tpl, **ctx):
    ctx.setdefault("user", getattr(request, "user", None))
    ctx.setdefault("csrf", auth.csrf_token())
    ctx.setdefault("hospital_name", Setting.get_value("hospital_name"))
    ctx.setdefault("flashes", pop_flashes())
    ctx.setdefault("today", today())
    ctx.setdefault("path", request.path)
    ctx.setdefault("demo", config.DEMO_MODE)
    return env.get_template(tpl).render(**ctx)


def form(name, default=""):
    v = request.forms.getunicode(name)
    return default if v is None else v.strip()


def form_bool(name):
    return request.forms.get(name) in ("1", "on", "true", "yes")


def form_int(name, default=0):
    try:
        return int(form(name) or default)
    except ValueError:
        return default


def form_list(name):
    return [x for x in request.forms.getall(name) if x]


def form_ids(name):
    """チェックボックス等で送られた ID の一覧（数字以外は無視）。"""
    return [int(x) for x in form_list(name) if x.isdigit()]


def query_int(name, default=0):
    try:
        return int(request.query.get(name) or default)
    except ValueError:
        return default


def send_bytes(data, filename, mime):
    response.content_type = mime
    response.set_header("Content-Disposition",
                        f"attachment; filename*=UTF-8''{quote(filename)}")
    return data


# ---------------------------------------------------------------- フック

@app.hook("before_request")
def _before():
    db.connect(reuse_if_open=True)
    if request.path.startswith("/static/"):
        return
    if config.DEMO_MODE:
        from .demo import maybe_auto_reset
        maybe_auto_reset()
    auth.load_session()


# 画面はすべて同梱の CSS/JS だけで動く（外部CDN不使用・インラインスクリプトなし）
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'self'")


@app.hook("after_request")
def _after():
    response.set_header("X-Frame-Options", "SAMEORIGIN")
    response.set_header("X-Content-Type-Options", "nosniff")
    response.set_header("Referrer-Policy", "same-origin")
    if not response.get_header("Content-Security-Policy"):
        response.set_header("Content-Security-Policy", CSP)
    if config.COOKIE_SECURE:
        response.set_header("Strict-Transport-Security", "max-age=31536000")
    if not request.path.startswith("/static/"):
        response.set_header("Cache-Control", "no-store")
    if not db.is_closed():
        db.close()


@app.error(400)
@app.error(401)
@app.error(403)
@app.error(404)
@app.error(405)
@app.error(413)
def _error(err: HTTPError):
    try:
        return render("error.html", code=err.status_code, message=err.body or "")
    except Exception:
        return f"{err.status_code} {err.body}"


@app.error(500)
def _error500(err: HTTPError):
    # 例外の内容（パス・SQL等）は画面に出さず、サーバのログにだけ残す
    import sys
    import traceback
    if err.exception is not None:
        print(f"[MedNotice] 500 {request.method} {request.path}: {err.exception!r}", file=sys.stderr)
        if err.traceback:
            print(err.traceback, file=sys.stderr)
    try:
        if not db.is_closed():
            db.close()
    except Exception:
        traceback.print_exc()
    try:
        return render("error.html", code=500,
                      message="サーバ内部でエラーが発生しました。時間をおいてやり直し、解決しない場合は管理者に連絡してください。")
    except Exception:
        return "500 Internal Server Error"


@app.route("/static/<path:path>")
def _static(path):
    resp = static_file(path, root=str(config.BASE_DIR / "static"))
    resp.set_header("Cache-Control", "public, max-age=86400")
    return resp


def setup_required():
    return not User.select().exists()
