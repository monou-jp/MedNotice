# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""掲示用PDF（A4/A3・縦横）の生成。ReportLab を使用し、外部サービスには依存しない。"""
import io
from html import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A3, A4, landscape, portrait
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle,
    Image, PageBreak, KeepTogether, NextPageTemplate,
)

from . import config, markup
from .files import path_of
from .models import Setting

LAYOUTS = {
    "A4P": ("A4 縦", portrait(A4), 1.0),
    "A4L": ("A4 横", landscape(A4), 1.0),
    "A3P": ("A3 縦", portrait(A3), 1.41),
    "A3L": ("A3 横", landscape(A3), 1.41),
}

_FONT = None


# PDF に埋め込む日本語フォントの探索順。
# ReportLab は TrueType 形式（.ttf / TrueType の .ttc）のみ埋め込める（OpenType/CFF の .otf は不可）。
FONT_CANDIDATES = [
    str(config.BASE_DIR / "fonts" / "ipaexg.ttf"),
    str(config.BASE_DIR / "fonts" / "ipag.ttf"),
    "C:/Windows/Fonts/BIZ-UDGothicR.ttc",
    "C:/Windows/Fonts/msgothic.ttc",
    "C:/Windows/Fonts/meiryo.ttc",
    "C:/Windows/Fonts/YuGothM.ttc",
    "/usr/share/fonts/opentype/ipaexfont-gothic/ipaexg.ttf",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/ipa-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/takao-gothic/TakaoGothic.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]

FONT_INFO = ""


def _try_ttf(path):
    from pathlib import Path
    if not path or not Path(path).exists():
        return False
    kw = {"subfontIndex": 0} if path.lower().endswith(".ttc") else {}
    pdfmetrics.registerFont(TTFont("MNJapanese", path, **kw))
    return True


def font_name():
    """日本語フォントを登録して名前を返す。見つからなければ埋め込みなしの CID フォント。
    CID フォントは閲覧側（Adobe Reader の日本語フォントパック等）に依存するため、
    閉域網では TrueType フォントの埋め込みを推奨（README参照）。"""
    global _FONT, FONT_INFO
    if _FONT:
        return _FONT
    candidates = ([config.PDF_FONT_PATH] if config.PDF_FONT_PATH else []) + FONT_CANDIDATES
    for path in candidates:
        try:
            if _try_ttf(path):
                _FONT, FONT_INFO = "MNJapanese", f"埋め込み: {path}"
                return _FONT
        except Exception:
            continue
    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    _FONT, FONT_INFO = "HeiseiKakuGo-W5", "埋め込みなし（HeiseiKakuGo-W5）"
    return _FONT


def _styles(scale):
    f = font_name()
    base = 15 * scale

    def st(name, size, lead=1.5, **kw):
        return ParagraphStyle(name, fontName=f, fontSize=size, leading=size * lead,
                              wordWrap="CJK", **kw)
    return {
        "title": st("title", 30 * scale, 1.3, alignment=TA_CENTER, spaceAfter=6 * scale * mm / 2),
        "h1": st("h1", 20 * scale, 1.35, spaceBefore=4 * scale * mm, spaceAfter=2 * scale * mm,
                 textColor=colors.HexColor("#0b4f6c")),
        "h2": st("h2", 17 * scale, 1.35, spaceBefore=3 * scale * mm, spaceAfter=1.5 * scale * mm,
                 textColor=colors.HexColor("#0b4f6c")),
        "p": st("p", base, 1.6, spaceAfter=2 * scale * mm),
        "li": st("li", base, 1.55, leftIndent=base * 1.3, bulletIndent=base * 0.2, bulletFontName=f, bulletFontSize=base * 0.8),
        "note": st("note", base, 1.55, borderColor=colors.HexColor("#c0392b"), borderWidth=1,
                   borderPadding=3 * scale * mm, backColor=colors.HexColor("#fdf2f0"),
                   spaceBefore=3 * scale * mm, spaceAfter=4 * scale * mm),
        "cell": st("cell", base * 0.9, 1.4),
        "cellh": st("cellh", base * 0.9, 1.4, textColor=colors.white),
        "foot": st("foot", 8 * scale, 1.3, alignment=TA_LEFT, textColor=colors.HexColor("#555555")),
        "hosp": st("hosp", 12 * scale, 1.3, alignment=TA_CENTER, textColor=colors.HexColor("#333333")),
    }


def _inline(text):
    t = escape(text)
    import re
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return t.replace("\n", "<br/>")


def _flow_for_version(v, width, scale, s):
    hospital = Setting.get_value("hospital_name")
    out = [Paragraph(_inline(hospital), s["hosp"]), Spacer(1, 3 * mm * scale),
           Paragraph(_inline(v.title), s["title"]), Spacer(1, 4 * mm * scale)]
    for kind, val in markup.parse(v.body):
        if kind == "h1":
            out.append(Paragraph(_inline(val), s["h1"]))
        elif kind == "h2":
            out.append(Paragraph(_inline(val), s["h2"]))
        elif kind == "p":
            out.append(Paragraph(_inline(val), s["p"]))
        elif kind == "note":
            out.append(Paragraph(_inline(val), s["note"]))
        elif kind == "ul":
            for x in val:
                out.append(Paragraph(_inline(x), s["li"], bulletText="●"))
            out.append(Spacer(1, 2 * mm * scale))
        elif kind == "table":
            rows = []
            if val["header"]:
                rows.append([Paragraph(_inline(c), s["cellh"]) for c in val["header"]])
            for r in val["rows"]:
                rows.append([Paragraph(_inline(c), s["cell"]) for c in r])
            ncol = max(len(r) for r in rows) if rows else 1
            rows = [r + [""] * (ncol - len(r)) for r in rows]
            t = Table(rows, colWidths=[width / ncol] * ncol, repeatRows=1 if val["header"] else 0)
            style = [
                ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#7f8c8d")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3 * scale),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3 * scale),
            ]
            if val["header"]:
                style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b4f6c")))
            t.setStyle(TableStyle(style))
            out.append(t)
            out.append(Spacer(1, 3 * mm * scale))
    for f in v.files():
        if f.is_image:
            try:
                p = path_of(f)
                img = Image(str(p))
                ratio = img.imageHeight / float(img.imageWidth or 1)
                w = min(width, img.imageWidth)
                img.drawWidth, img.drawHeight = w, w * ratio
                maxh = 150 * mm * scale
                if img.drawHeight > maxh:
                    img.drawHeight = maxh
                    img.drawWidth = maxh / ratio
                img.hAlign = "CENTER"
                out.append(KeepTogether([Spacer(1, 3 * mm), img]))
            except Exception:
                continue
    return out


def _footer_factory(v, scale):
    f = font_name()

    def draw(canvas, doc):
        w, h = canvas._pagesize
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#0b4f6c"))
        canvas.rect(0, h - 6 * mm, w, 6 * mm, stroke=0, fill=1)
        canvas.setFont(f, 7.5 * scale)
        canvas.setFillColor(colors.HexColor("#555555"))
        parts = [f"掲示事項 {v.item.code}", v.label]
        if v.effective_from:
            parts.append(f"掲示開始 {v.effective_from:%Y/%m/%d}")
        if v.valid_until:
            parts.append(f"掲示期限 {v.valid_until:%Y/%m/%d}")
        canvas.drawString(12 * mm, 8 * mm, "　".join(parts))
        canvas.drawRightString(w - 12 * mm, 8 * mm, f"{doc.page}")
        canvas.restoreState()
    return draw


def build_posters(versions, layout=None):
    """版のリストから掲示用PDFを作る。layout 未指定時は各版の pdf_layout を使う。"""
    buf = io.BytesIO()
    first_layout = layout or (versions[0].pdf_layout if versions else "A4P")
    doc = BaseDocTemplate(buf, pagesize=LAYOUTS.get(first_layout, LAYOUTS["A4P"])[1],
                          title="掲示物", author=Setting.get_value("hospital_name"))
    templates, story = [], []
    for i, v in enumerate(versions):
        lay = layout or v.pdf_layout or "A4P"
        _, size, scale = LAYOUTS.get(lay, LAYOUTS["A4P"])
        margin = 15 * mm * scale
        frame = Frame(margin, 14 * mm, size[0] - margin * 2, size[1] - margin - 20 * mm, id=f"f{i}")
        tid = f"t{i}"
        templates.append(PageTemplate(id=tid, frames=[frame], pagesize=size,
                                      onPage=_footer_factory(v, scale)))
        if i == 0:
            pass
        else:
            story.append(NextPageTemplate(tid))
            story.append(PageBreak())
        story += _flow_for_version(v, size[0] - margin * 2, scale, _styles(scale))
    doc.addPageTemplates(templates or [PageTemplate(id="empty", frames=[Frame(20, 20, 500, 760)])])
    if not story:
        story = [Spacer(1, 1)]
    doc.build(story)
    return buf.getvalue()
