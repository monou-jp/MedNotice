# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""掲示本文の簡易記法。

院内の担当者が迷わず書けるよう、Markdown のごく一部だけを採用する。

    # 大見出し
    ## 小見出し
    - 箇条書き（「・」で始めても可）
    | 曜日 | 午前 | 午後 |      ← 表（2行目に |---| を書くと1行目が見出し行）
    |---|---|---|
    | 月 | 山田 | 佐藤 |
    !! 注意書き（枠で囲んで強調）
    **太字**

空行で段落を区切る。HTML タグはすべてエスケープする（安全のため）。
"""
import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*")


def parse(text):
    blocks = []
    para, ul, table = [], None, None

    def flush_para():
        nonlocal para
        if para:
            blocks.append(("p", "\n".join(para)))
            para = []

    def flush_ul():
        nonlocal ul
        if ul:
            blocks.append(("ul", ul))
        ul = None

    def flush_table():
        nonlocal table
        if table:
            blocks.append(("table", table))
        table = None

    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            flush_para(); flush_ul()
            cells = [c.strip() for c in s[1:-1].split("|")]
            if table is None:
                table = {"header": None, "rows": []}
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and table["rows"] and table["header"] is None:
                table["header"] = table["rows"].pop()
            else:
                table["rows"].append(cells)
            continue
        flush_table()
        if not s:
            flush_para(); flush_ul()
            continue
        if s.startswith("## "):
            flush_para(); flush_ul(); blocks.append(("h2", s[3:].strip())); continue
        if s.startswith("# "):
            flush_para(); flush_ul(); blocks.append(("h1", s[2:].strip())); continue
        if s.startswith("!!"):
            flush_para(); flush_ul(); blocks.append(("note", s[2:].strip())); continue
        if s.startswith("- ") or s.startswith("・"):
            flush_para()
            ul = ul or []
            ul.append(s[2:].strip() if s.startswith("- ") else s[1:].strip())
            continue
        flush_ul()
        para.append(s)
    flush_para(); flush_ul(); flush_table()
    return blocks


def inline_html(text):
    t = html.escape(text)
    t = _BOLD.sub(r"<strong>\1</strong>", t)
    return t.replace("\n", "<br>")


def to_html(text, cls_prefix="mn"):
    """本文を HTML 断片に変換。cls_prefix は書き出し先サイトとのクラス名衝突回避用。"""
    out = []
    p = cls_prefix
    for kind, val in parse(text):
        if kind == "h1":
            out.append(f'<h3 class="{p}-h1">{inline_html(val)}</h3>')
        elif kind == "h2":
            out.append(f'<h4 class="{p}-h2">{inline_html(val)}</h4>')
        elif kind == "p":
            out.append(f'<p class="{p}-p">{inline_html(val)}</p>')
        elif kind == "note":
            out.append(f'<p class="{p}-note">{inline_html(val)}</p>')
        elif kind == "ul":
            lis = "".join(f"<li>{inline_html(x)}</li>" for x in val)
            out.append(f'<ul class="{p}-ul">{lis}</ul>')
        elif kind == "table":
            rows = []
            if val["header"]:
                rows.append("<thead><tr>" + "".join(
                    f"<th>{inline_html(c)}</th>" for c in val["header"]) + "</tr></thead>")
            rows.append("<tbody>" + "".join(
                "<tr>" + "".join(f"<td>{inline_html(c)}</td>" for c in r) + "</tr>"
                for r in val["rows"]) + "</tbody>")
            out.append(f'<div class="{p}-table-wrap"><table class="{p}-table">{"".join(rows)}</table></div>')
    return "\n".join(out)


def to_plain(text):
    """差分表示・検索用のプレーンテキスト。"""
    lines = []
    for kind, val in parse(text):
        if kind in ("h1", "h2", "p", "note"):
            lines.append(_BOLD.sub(r"\1", val))
        elif kind == "ul":
            lines += ["・" + _BOLD.sub(r"\1", x) for x in val]
        elif kind == "table":
            if val["header"]:
                lines.append(" | ".join(val["header"]))
            lines += [" | ".join(r) for r in val["rows"]]
    return "\n".join(lines)
