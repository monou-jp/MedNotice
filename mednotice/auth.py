# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""認証・セッション・CSRF・権限・監査ログ。

- パスワードは PBKDF2-SHA256（標準ライブラリのみ）
- セッションはサーバ側テーブル＋ランダムトークンの Cookie（HttpOnly, SameSite=Lax）
- POST はすべて CSRF トークンを検証
"""
import datetime as dt
import functools
import hashlib
import hmac
import secrets
from urllib.parse import quote

import bottle
from bottle import request, response, redirect, abort

from . import config
from .models import User, Session, AuditLog, now

COOKIE_NAME = "mednotice_sid"

# request.user / request.session を参照できるようにする（実体は environ に保持）
bottle.BaseRequest.user = property(lambda self: self.environ.get("mn.user"))
bottle.BaseRequest.session = property(lambda self: self.environ.get("mn.session"))
PBKDF2_ITER = 260_000


# ---------------------------------------------------------------- パスワード

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ITER)
    return f"pbkdf2_sha256${PBKDF2_ITER}${salt}${dk.hex()}"


_DUMMY_HASH = None


def verify_dummy(password: str):
    """存在しないユーザーでも同程度の時間をかけ、応答時間からID の有無を推測されにくくする。"""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_hex(8))
    verify_password(password, _DUMMY_HASH)
    return False


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, it, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(it))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def password_problem(password: str):
    """パスワードの最低要件。問題があればメッセージを返す。"""
    if len(password) < 10:
        return "パスワードは10文字以上にしてください。"
    kinds = sum([any(c.isdigit() for c in password),
                 any(c.isalpha() for c in password),
                 any(not c.isalnum() for c in password)])
    if kinds < 2:
        return "英字・数字・記号のうち2種類以上を含めてください。"
    return None


# ---------------------------------------------------------------- セッション

def client_ip():
    """操作ログに記録する接続元IP。X-Forwarded-For は MEDNOTICE_TRUST_PROXY=1 のときだけ信頼する。"""
    if config.TRUST_PROXY:
        route = request.environ.get("HTTP_X_FORWARDED_FOR", "")
        if route:
            # プロキシが付け足した末尾の値を使う（先頭はクライアントが自由に書ける）
            return route.split(",")[-1].strip()[:64]
    return request.environ.get("REMOTE_ADDR", "")[:64]


def revoke_sessions(user, keep_current=False):
    """パスワード変更・再設定時に、そのユーザーの既存セッションを失効させる。"""
    q = Session.delete().where(Session.user == user)
    cur = request.environ.get("mn.session") if keep_current else None
    if cur is not None:
        q = q.where(Session.token != cur.token)
    q.execute()


def safe_next(nxt):
    """ログイン後の遷移先。自サイト内のパスだけを許可する（オープンリダイレクト対策）。"""
    nxt = (nxt or "").strip()
    prefix = config.URL_PREFIX + "/"
    if (not nxt.startswith(prefix) or nxt.startswith("//") or "\\" in nxt
            or any(ord(c) < 0x20 or ord(c) == 0x7f for c in nxt)):
        return None
    return nxt


def login_user(user: User):
    token = Session.new_token()
    Session.create(
        token=token, user=user, csrf=secrets.token_urlsafe(24),
        expires_at=now() + dt.timedelta(hours=config.SESSION_HOURS), ip=client_ip(),
    )
    response.set_cookie(COOKIE_NAME, token, path=config.URL_PREFIX or "/", httponly=True,
                        samesite="lax", secure=config.COOKIE_SECURE,
                        max_age=int(config.SESSION_HOURS * 3600))
    user.failed_count = 0
    user.locked_until = None
    user.last_login_at = now()
    user.save()


def logout_current():
    token = request.get_cookie(COOKIE_NAME)
    if token:
        Session.delete().where(Session.token == token).execute()
    response.delete_cookie(COOKIE_NAME, path=config.URL_PREFIX or "/")


def load_session():
    """リクエストごとに呼ぶ。request.user / request.session を設定する。"""
    request.environ["mn.user"] = None
    request.environ["mn.session"] = None
    token = request.get_cookie(COOKIE_NAME)
    if not token:
        return
    s = Session.get_or_none(Session.token == token)
    if not s:
        return
    if s.expires_at < now() or not s.user.active:
        s.delete_instance()
        return
    request.environ["mn.session"] = s
    request.environ["mn.user"] = s.user


def purge_sessions():
    Session.delete().where(Session.expires_at < now()).execute()


def csrf_token():
    s = getattr(request, "session", None)
    return s.csrf if s else ""


def check_csrf():
    if request.method != "POST":
        return
    s = getattr(request, "session", None)
    sent = request.forms.get("_csrf") or request.headers.get("X-CSRF-Token", "")
    if not s or not sent or not hmac.compare_digest(s.csrf, sent):
        abort(403, "CSRFトークンが不正です。画面を再読み込みしてやり直してください。")


# ---------------------------------------------------------------- 権限

def url(path):
    return config.URL_PREFIX + path


def require(role="viewer"):
    """ルートに付けるデコレータ。未ログインはログイン画面へ、権限不足は403。"""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            u = getattr(request, "user", None)
            if u is None:
                nxt = request.fullpath
                if request.query_string:
                    nxt += "?" + request.query_string
                redirect(url("/login") + "?next=" + quote(nxt, safe=""))
            if u.must_change_password and request.fullpath not in (url("/account/password"), url("/logout")):
                redirect(url("/account/password"))
            if not u.has_role(role):
                abort(403, "この操作を行う権限がありません。")
            check_csrf()
            return fn(*a, **kw)
        return wrapper
    return deco


# ---------------------------------------------------------------- 監査ログ

def audit(action, target_type="", target_id="", summary="", user=None):
    u = user if user is not None else getattr(request, "user", None)
    try:
        ip = client_ip()
    except Exception:
        ip = ""
    AuditLog.create(
        user=u, username=(u.username if u else ""), action=action,
        target_type=target_type, target_id=str(target_id or ""), summary=summary[:2000], ip=ip,
    )
