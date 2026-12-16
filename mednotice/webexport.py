# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""ホームページ用 HTML の書き出し。

出力（ZIP）:
  keiji.html               院内掲示事項の一覧ページ（単体で完結する静的HTML。そのままアップロード可）
  embed/<コード>.html       事項ごとの埋め込み部品（WordPress の「カスタムHTML」ブロック等に貼る）
  embed/mednotice-embed.css 埋め込み部品用のスタイル（クラス名は mn- で始まり既存サイトと衝突しにくい）
  items.json               掲載内容のJSON（CMS側で取り込む場合）
  files/                   添付PDF・画像
  README.txt               組み込み方法

各部品には <!-- mednotice:K-001:v3 --> という版マーカーと data-mn-version 属性を入れる。
URL点検はこのマーカーを探して「現行版が載っているか」を判定する。
"""
import datetime as dt
import html
import io
import json
import re
import zipfile
from pathlib import Path

from . import markup
from .files import path_of
from .models import Item, Setting, today

EMBED_CSS = """/* MedNotice 書き出し部品用スタイル。必要に応じて既存サイトの色に合わせて調整してください */
.mn-wrap{font-size:1rem;line-height:1.8;color:inherit}
.mn-item{margin:0 0 2.5em;padding:0 0 1.5em;border-bottom:1px solid #ddd}
.mn-item:last-child{border-bottom:none}
.mn-title{font-size:1.25em;margin:0 0 .6em;padding:.3em .6em;border-left:5px solid #0b4f6c;background:#f3f7f9}
.mn-h1{font-size:1.1em;margin:1.2em 0 .4em}
.mn-h2{font-size:1em;margin:1em 0 .3em}
.mn-p{margin:0 0 .8em}
.mn-ul{margin:0 0 1em 1.4em;padding:0}
.mn-note{border:1px solid #c0392b;background:#fdf2f0;padding:.6em .8em;margin:0 0 1em}
.mn-table-wrap{overflow-x:auto;margin:0 0 1em}
.mn-table{border-collapse:collapse;min-width:60%}
.mn-table th,.mn-table td{border:1px solid #999;padding:.35em .6em;text-align:left;vertical-align:top}
.mn-table th{background:#0b4f6c;color:#fff}
.mn-files{margin:.5em 0 0;padding:0;list-style:none}
.mn-files img{max-width:100%;height:auto}
.mn-meta{font-size:.85em;color:#666;margin:.8em 0 0}
.mn-toc{margin:0 0 2em;padding:1em 1.4em;background:#f7f7f7}
.mn-toc ol{margin:0;padding-left:1.4em}
"""


def jdate(d):
    return f"{d.year}年{d.month}月{d.day}日"


def _esc(s):
    return html.escape(s or "")


def _comment(s):
    """HTMLコメント内に入れる文字列。コメントを閉じられないよう > を無効化する。"""
    return (s or "").replace(">", "&gt;")


def _safe_code(code):
    """ZIP 内のファイル名に使うコード（パス区切り等を除去）。"""
    return re.sub(r"[^0-9A-Za-z_.\-]", "_", code or "").strip(".") or "item"


def export_items(require_web=True):
    q = Item.select().where(Item.active == True).order_by(Item.sort_order, Item.code)  # noqa: E712
    out = []
    for it in q:
        if require_web and not it.requires_web:
            continue
        v = it.current_version
        if v:
            out.append((it, v))
    return out


def _file_name(v, f, idx):
    ext = Path(f.original_name).suffix.lower() or ".bin"
    if not re.fullmatch(r"\.[0-9a-z]{1,5}", ext):
        ext = ".bin"
    return f"{_safe_code(v.item.code)}-v{v.version_no}-{idx}{ext}"


def item_fragment(it, v, asset_base="files/", heading_tag="h2", with_meta=True):
    parts = [f"<!-- {_comment(v.marker)} -->",
             f'<section class="mn-item" id="{_esc(it.anchor)}" data-mn-version="{_esc(v.marker)}">',
             f'<{heading_tag} class="mn-title">{_esc(v.title)}</{heading_tag}>',
             markup.to_html(v.body)]
    files = list(v.files())
    if files:
        parts.append('<ul class="mn-files">')
        for i, f in enumerate(files, 1):
            href = asset_base + _file_name(v, f, i)
            if f.is_image:
                parts.append(f'<li><img src="{_esc(href)}" alt="{_esc(v.title)}" loading="lazy"></li>')
            else:
                parts.append(f'<li><a href="{_esc(href)}" target="_blank" rel="noopener">'
                             f'{_esc(f.original_name)}（PDF）</a></li>')
        parts.append("</ul>")
    if with_meta:
        meta = []
        if v.effective_from:
            meta.append("掲載開始日：" + jdate(v.effective_from))
        if v.valid_until:
            meta.append("掲載期限：" + jdate(v.valid_until))
        if meta:
            parts.append(f'<p class="mn-meta">{"　".join(meta)}</p>')
    parts.append("</section>")
    parts.append(f"<!-- /{_comment(v.marker)} -->")
    return "\n".join(parts)


def list_page(pairs, asset_base="files/", standalone=True):
    hosp = Setting.get_value("hospital_name")
    toc = "".join(f'<li><a href="#{_esc(it.anchor)}">{_esc(v.title)}</a></li>' for it, v in pairs)
    body = "\n".join(item_fragment(it, v, asset_base) for it, v in pairs)
    inner = (f'<div class="mn-wrap">\n<p class="mn-meta">最終更新：{jdate(today())}</p>\n'
             f'<nav class="mn-toc"><ol>{toc}</ol></nav>\n{body}\n</div>')
    if not standalone:
        return inner
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>院内掲示事項｜{_esc(hosp)}</title>
<meta name="generator" content="MedNotice">
<style>
body{{font-family:"Hiragino Kaku Gothic ProN","Hiragino Sans","Yu Gothic UI","Meiryo",sans-serif;margin:0;background:#fff;color:#222}}
.mn-page{{max-width:960px;margin:0 auto;padding:24px 16px 64px}}
.mn-page>h1{{font-size:1.6em;border-bottom:3px solid #0b4f6c;padding-bottom:.3em}}
{EMBED_CSS}
</style>
</head>
<body>
<main class="mn-page">
<h1>院内掲示事項</h1>
<p>{_esc(hosp)}が保険医療機関として掲示している事項です。</p>
{inner}
</main>
</body>
</html>
"""


def build_zip(require_web=True):
    pairs = export_items(require_web)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("keiji.html", list_page(pairs, "files/"))
        z.writestr("keiji-body.html", list_page(pairs, "files/", standalone=False))
        z.writestr("embed/mednotice-embed.css", EMBED_CSS)
        data = {"generated_at": dt.datetime.now().isoformat(timespec="seconds"),
                "hospital": Setting.get_value("hospital_name"), "items": []}
        for it, v in pairs:
            z.writestr(f"embed/{_safe_code(it.code)}.html", item_fragment(it, v, "../files/"))
            files = []
            for i, f in enumerate(v.files(), 1):
                name = _file_name(v, f, i)
                try:
                    z.write(path_of(f), "files/" + name)
                except Exception:
                    continue
                files.append({"name": f.original_name, "path": "files/" + name, "type": f.mime})
            data["items"].append({
                "code": it.code, "anchor": it.anchor, "category": it.category, "title": v.title,
                "version": v.version_no, "marker": v.marker,
                "effective_from": v.effective_from.isoformat() if v.effective_from else None,
                "valid_until": v.valid_until.isoformat() if v.valid_until else None,
                "body_text": markup.to_plain(v.body), "body_html": markup.to_html(v.body),
                "files": files,
            })
        z.writestr("items.json", json.dumps(data, ensure_ascii=False, indent=2))
        z.writestr("README.txt", README_TXT)
    return buf.getvalue(), len(pairs)


README_TXT = """MedNotice ホームページ書き出しデータ
====================================

■ そのまま公開する場合
  keiji.html と files/ フォルダを、ホームページの同じ階層にアップロードしてください。
  例) https://www.example-hospital.jp/keiji/keiji.html

■ 既存ページのデザインの中に入れる場合
  keiji-body.html の中身を、既存ページの本文部分に貼り付けてください。
  スタイルは embed/mednotice-embed.css を読み込むか、中身を既存CSSに追記します。

■ WordPress 等の CMS で事項ごとに入れる場合
  embed/<コード>.html の中身を「カスタムHTML」ブロックに貼り付けてください。
  添付ファイルはメディアにアップロードし、リンク先を書き換えてください。

■ 版マーカーについて
  <!-- mednotice:K-001:v3 --> のコメントは削除しないでください。
  MedNotice の「掲載先URL点検」が、現行版が掲載されているかの確認に使います。

■ JSON
  items.json に全事項の本文（HTML・テキスト）と版情報が入っています。
"""
