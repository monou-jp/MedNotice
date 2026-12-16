# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""掲載先URLの点検（任意機能）。

設定「URL点検を有効にする」がオフの間は一切外部にアクセスしない。
送るのは通常のGETリクエストのみで、業務データは送信しない。
"""
import re
import urllib.request

from .models import Setting, WebTarget, now

UA = "MedNotice-URLCheck/1.0"
MAX_BYTES = 3 * 1024 * 1024


class CheckDisabled(RuntimeError):
    pass


def enabled():
    return Setting.get_bool("url_check_enabled")


def normalize_url(url):
    """日本語ドメイン・日本語パスを含むURLを通信できる形にする。"""
    from urllib.parse import urlsplit, urlunsplit, quote
    p = urlsplit(url.strip())
    host = p.hostname.encode("idna").decode("ascii") if p.hostname else ""
    netloc = host + (f":{p.port}" if p.port else "")
    return urlunsplit((p.scheme, netloc, quote(p.path, safe="/%:@!$&'()*+,;="),
                       quote(p.query, safe="=&%+/?:@"), ""))


def fetch(url):
    url = normalize_url(url)
    proxy = Setting.get_value("url_check_proxy").strip()
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with opener.open(req, timeout=Setting.get_int("url_check_timeout", 10)) as r:
        raw = r.read(MAX_BYTES)
        charset = r.headers.get_content_charset() or "utf-8"
    for enc in (charset, "utf-8", "cp932", "euc_jp"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def check_target(t: WebTarget):
    if not enabled():
        raise CheckDisabled("URL点検は無効に設定されています（設定画面で有効化できます）。")
    if not re.match(r"^https?://", t.url or ""):
        t.last_check_result, t.last_check_detail = "error", "http(s):// で始まるURLではありません"
    else:
        cur = t.item.current_version
        try:
            text = fetch(t.url)
            markers = set(re.findall(r"mednotice:" + re.escape(t.item.code) + r":v(\d+)", text))
            if cur and str(cur.version_no) in markers:
                t.last_check_result, t.last_check_detail = "ok", f"現行版マーカー（{cur.marker}）を確認"
            elif markers:
                t.last_check_result = "old"
                t.last_check_detail = "旧版のマーカーのみ検出: " + ", ".join(f"v{m}" for m in sorted(markers))
            else:
                kw = (t.check_keyword or (cur.title if cur else t.item.name)).strip()
                if kw and kw in text:
                    t.last_check_result = "keyword"
                    t.last_check_detail = f"版マーカーは無いがキーワード「{kw}」を確認（版は未確認）"
                else:
                    t.last_check_result = "missing"
                    t.last_check_detail = f"版マーカー・キーワード「{kw}」とも見つかりません"
        except Exception as e:  # ネットワーク不通・404 等
            t.last_check_result, t.last_check_detail = "error", f"{type(e).__name__}: {e}"[:500]
    t.last_check_at = now()
    t.save()
    return t.last_check_result


def check_all():
    results = {}
    for t in WebTarget.select().where(WebTarget.active == True):  # noqa: E712
        results[t.id] = check_target(t)
    return results
