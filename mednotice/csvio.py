# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""CSV インポート／エクスポート。

- 出力は Excel でそのまま開けるよう UTF-8（BOM付き）
- 取込は UTF-8 / UTF-8(BOM) / Shift_JIS(CP932) を自動判定
- 要否列は「要/不要」「○/×」「1/0」「はい/いいえ」「TRUE/FALSE」のいずれでも可
"""
import csv
import datetime as dt
import io

from .models import (
    db, Item, BasisMaster, ItemBasis, Location, ItemLocation, WebTarget, Department,
    Posting, WebPosting, AuditLog, User, ItemVersion, today, now, ROLE_LABELS,
)
from .services import parse_date, validate_item_code, validate_url

TRUE_WORDS = {"1", "要", "必要", "○", "〇", "はい", "yes", "y", "true", "有", "あり", "on"}


def to_bool(s, default=False):
    if s is None or str(s).strip() == "":
        return default
    return str(s).strip().lower() in TRUE_WORDS


def b(v):
    return "要" if v else "不要"


def decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp932"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(x):
    """Excel で開いたときに数式として実行されないようにする（CSVインジェクション対策）。
    先頭が = + - @ 等の文字列には ' を付ける。本文の箇条書き「- 」と数値はそのまま。"""
    if x is None:
        return ""
    if not isinstance(x, str):
        return x
    if x.startswith(_FORMULA_START) and not x.startswith("- "):
        try:
            float(x)
            return x
        except ValueError:
            return "'" + x
    return x


def uncell(x):
    """csv_cell で付けた ' を取込時に外す。"""
    if isinstance(x, str) and x.startswith("'") and x[1:2] and x[1] in _FORMULA_START:
        return x[1:]
    return x


def rows_from(data: bytes):
    return [{(k or "").strip(): uncell(v) for k, v in r.items()}
            for r in csv.DictReader(io.StringIO(decode(data)))]


def write_csv(header, rows):
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow([csv_cell(x) for x in r])
    return buf.getvalue().encode("utf-8")


def _d(x):
    return x.isoformat() if isinstance(x, (dt.date, dt.datetime)) else (x or "")


def dept_by_name(name):
    name = (name or "").strip()
    if not name:
        return None
    d, _ = Department.get_or_create(name=name)
    return d


# ---------------------------------------------------------------- エクスポート

ITEM_HEADER = ["コード", "名称", "区分", "説明", "担当部署", "院内掲示", "Web掲載", "変わりやすい情報",
               "見直し周期(月)", "次回見直し日", "根拠コード", "掲示場所コード", "掲載先URL",
               "有効", "表示順", "現行版", "現行版適用日", "掲示期限", "掲示見出し", "本文"]


def export_items():
    rows = []
    for it in Item.select().order_by(Item.sort_order, Item.code):
        v = it.current_version
        rows.append([
            it.code, it.name, it.category, it.description, it.department.name if it.department else "",
            b(it.requires_onsite), b(it.requires_web), b(it.volatile), it.review_months,
            _d(it.next_review_date),
            ";".join(sorted({x.lineage_code for x in it.bases()})),
            ";".join(l.location.code for l in it.location_links),
            ";".join(t.url for t in it.web_targets if t.active),
            "1" if it.active else "0", it.sort_order,
            v.version_no if v else "", _d(v.effective_from) if v else "", _d(v.valid_until) if v else "",
            v.title if v else "", v.body if v else "",
        ])
    return write_csv(ITEM_HEADER, rows)


BASIS_HEADER = ["系列コード", "区分", "名称", "根拠（告示・通知・規程等）", "掲示義務の内容", "院内掲示",
                "Web掲載", "適用開始", "適用終了", "サンプル", "取込元", "備考"]


def export_basis():
    rows = [[x.lineage_code, x.category, x.title, x.reference, x.requirement, b(x.requires_onsite),
             b(x.requires_web), _d(x.valid_from), _d(x.valid_to), "1" if x.is_sample else "0",
             x.source_system, x.note]
            for x in BasisMaster.select().order_by(BasisMaster.lineage_code, BasisMaster.valid_from)]
    return write_csv(BASIS_HEADER, rows)


LOC_HEADER = ["コード", "名称", "エリア", "階", "担当部署", "点検周期(日)", "前回点検日", "備考", "有効", "表示順"]


def export_locations():
    rows = [[l.code, l.name, l.area, l.floor, l.department.name if l.department else "",
             l.inspection_days, _d(l.last_inspected), l.note, "1" if l.active else "0", l.sort_order]
            for l in Location.select().order_by(Location.sort_order, Location.code)]
    return write_csv(LOC_HEADER, rows)


def export_postings():
    rows = []
    q = (Posting.select().join(Item).switch(Posting).join(Location)
         .order_by(Item.code, Location.code, Posting.posted_on))
    for p in q:
        rows.append([p.item.code, p.item.name, p.location.code, p.location.name, p.version.version_no,
                     _d(p.posted_on), _d(p.removed_on), p.posted_by.display_name if p.posted_by else "",
                     p.note])
    return write_csv(["事項コード", "事項名", "場所コード", "場所名", "版", "掲示開始", "掲示終了", "登録者", "備考"], rows)


def export_web_postings():
    rows = []
    for p in WebPosting.select().join(WebTarget).order_by(WebTarget.item, WebPosting.published_on):
        t = p.target
        rows.append([t.item.code, t.item.name, t.url, p.version.version_no, _d(p.published_on),
                     _d(p.unpublished_on), p.published_by.display_name if p.published_by else "",
                     t.last_check_result, _d(t.last_check_at)])
    return write_csv(["事項コード", "事項名", "URL", "版", "掲載開始", "掲載終了", "登録者",
                      "最終URL点検結果", "最終URL点検日時"], rows)


def export_audit(limit=None):
    q = AuditLog.select().order_by(AuditLog.ts.desc())
    if limit:
        q = q.limit(limit)
    rows = [[_d(a.ts), a.username, a.action, a.target_type, a.target_id, a.summary, a.ip] for a in q]
    return write_csv(["日時", "ユーザー", "操作", "対象種別", "対象ID", "内容", "IPアドレス"], rows)


def export_users():
    rows = [[u.username, u.display_name, ROLE_LABELS.get(u.role, u.role),
             u.department.name if u.department else "", u.email, "1" if u.active else "0",
             _d(u.last_login_at)] for u in User.select().order_by(User.username)]
    return write_csv(["ログインID", "氏名", "権限", "部署", "メール", "有効", "最終ログイン"], rows)


# ---------------------------------------------------------------- インポート

class ImportResult:
    def __init__(self):
        self.created = 0
        self.updated = 0
        self.errors = []

    def __str__(self):
        s = f"新規 {self.created} 件、更新 {self.updated} 件"
        if self.errors:
            s += f"、エラー {len(self.errors)} 件"
        return s


def import_basis(data: bytes, source="CSV"):
    """根拠マスタの取込。系列コード＋適用開始が同じ行は更新、違えば新しい版として追加し、
    同系列で適用終了が空の旧版は「新版の適用開始の前日」で締める。
    施設基準・届出管理システムからの「掲示物」要件の取込にも使う。"""
    res = ImportResult()
    for i, r in enumerate(rows_from(data), start=2):
        try:
            code = (r.get("系列コード") or "").strip()
            title = (r.get("名称") or "").strip()
            if not code or not title:
                raise ValueError("系列コードと名称は必須です")
            vf = parse_date(r.get("適用開始"))
            vt = parse_date(r.get("適用終了"))
            with db.atomic():
                q = BasisMaster.select().where(BasisMaster.lineage_code == code)
                row = q.where(BasisMaster.valid_from == vf).first() if vf else \
                    q.where(BasisMaster.valid_from.is_null()).first()
                fields = dict(
                    category=(r.get("区分") or "施設基準").strip(), title=title,
                    reference=(r.get("根拠（告示・通知・規程等）") or r.get("根拠") or "").strip(),
                    requirement=(r.get("掲示義務の内容") or "").strip(),
                    requires_onsite=to_bool(r.get("院内掲示"), True),
                    requires_web=to_bool(r.get("Web掲載"), False),
                    valid_to=vt, is_sample=to_bool(r.get("サンプル")),
                    source_system=(r.get("取込元") or source).strip(), note=(r.get("備考") or "").strip(),
                    updated_at=now(),
                )
                if row:
                    for k, v in fields.items():
                        setattr(row, k, v)
                    row.save()
                    res.updated += 1
                else:
                    if vf:
                        prev = (BasisMaster.select().where(
                            (BasisMaster.lineage_code == code) & (BasisMaster.valid_to.is_null())
                            & ((BasisMaster.valid_from.is_null()) | (BasisMaster.valid_from < vf))))
                        for p in prev:
                            p.valid_to = vf - dt.timedelta(days=1)
                            p.save()
                    new = BasisMaster.create(lineage_code=code, valid_from=vf, **fields)
                    # 既存の掲示事項の紐付けを新版にも引き継ぐ
                    old_ids = [x.id for x in BasisMaster.select().where(
                        (BasisMaster.lineage_code == code) & (BasisMaster.id != new.id))]
                    if old_ids:
                        items = {l.item_id for l in ItemBasis.select().where(ItemBasis.basis.in_(old_ids))}
                        for iid in items:
                            ItemBasis.get_or_create(item=iid, basis=new)
                    res.created += 1
        except Exception as e:
            res.errors.append(f"{i}行目: {e}")
    return res


def import_locations(data: bytes):
    res = ImportResult()
    for i, r in enumerate(rows_from(data), start=2):
        try:
            code = (r.get("コード") or "").strip()
            name = (r.get("名称") or "").strip()
            if not code or not name:
                raise ValueError("コードと名称は必須です")
            loc = Location.get_or_none(Location.code == code)
            fields = dict(
                name=name, area=(r.get("エリア") or "").strip(), floor=(r.get("階") or "").strip(),
                department=dept_by_name(r.get("担当部署")),
                inspection_days=int(r.get("点検周期(日)") or 90), note=(r.get("備考") or "").strip(),
                active=to_bool(r.get("有効"), True), sort_order=int(r.get("表示順") or 0),
            )
            if r.get("前回点検日"):
                fields["last_inspected"] = parse_date(r.get("前回点検日"))
            if loc:
                for k, v in fields.items():
                    setattr(loc, k, v)
                loc.save()
                res.updated += 1
            else:
                Location.create(code=code, **fields)
                res.created += 1
        except Exception as e:
            res.errors.append(f"{i}行目: {e}")
    return res


def import_items(data: bytes, user=None):
    """掲示事項の取込。既存Excel台帳からの移行を想定し、
    「掲示見出し」「本文」があり版が未登録の事項には第1版（現行版）を作る。"""
    res = ImportResult()
    for i, r in enumerate(rows_from(data), start=2):
        try:
            code = (r.get("コード") or "").strip()
            name = (r.get("名称") or "").strip()
            if not code or not name:
                raise ValueError("コードと名称は必須です")
            code = validate_item_code(code)
            urls = [validate_url(x) for x in filter(None, [x.strip() for x in (r.get("掲載先URL") or "").split(";")])]
            with db.atomic():
                it = Item.get_or_none(Item.code == code)
                fields = dict(
                    name=name, category=(r.get("区分") or "施設基準").strip(),
                    description=(r.get("説明") or "").strip(), department=dept_by_name(r.get("担当部署")),
                    requires_onsite=to_bool(r.get("院内掲示"), True),
                    requires_web=to_bool(r.get("Web掲載"), False),
                    volatile=to_bool(r.get("変わりやすい情報")),
                    review_months=int(r.get("見直し周期(月)") or 12),
                    next_review_date=parse_date(r.get("次回見直し日")),
                    active=to_bool(r.get("有効"), True), sort_order=int(r.get("表示順") or 0),
                    updated_at=now(),
                )
                if it:
                    for k, v in fields.items():
                        setattr(it, k, v)
                    it.save()
                    res.updated += 1
                else:
                    it = Item.create(code=code, **fields)
                    res.created += 1
                for bc in filter(None, [x.strip() for x in (r.get("根拠コード") or "").split(";")]):
                    for bm in BasisMaster.select().where(BasisMaster.lineage_code == bc):
                        ItemBasis.get_or_create(item=it, basis=bm)
                    if not BasisMaster.select().where(BasisMaster.lineage_code == bc).exists():
                        res.errors.append(f"{i}行目: 根拠コード {bc} が根拠マスタにありません（紐付けをスキップ）")
                for lc in filter(None, [x.strip() for x in (r.get("掲示場所コード") or "").split(";")]):
                    loc = Location.get_or_none(Location.code == lc)
                    if loc:
                        ItemLocation.get_or_create(item=it, location=loc)
                    else:
                        res.errors.append(f"{i}行目: 掲示場所コード {lc} がありません（スキップ）")
                for u in urls:
                    WebTarget.get_or_create(item=it, url=u)
                title = (r.get("掲示見出し") or "").strip()
                body = r.get("本文") or ""
                if title and not ItemVersion.select().where(ItemVersion.item == it).exists():
                    ItemVersion.create(
                        item=it, version_no=1, title=title, body=body, status="current",
                        effective_from=parse_date(r.get("現行版適用日")) or today(),
                        valid_until=parse_date(r.get("掲示期限")), created_by=user,
                        change_summary="CSV取込（既存台帳からの移行）", decided_by=user, decided_at=now(),
                    )
        except Exception as e:
            res.errors.append(f"{i}行目: {e}")
    return res


TEMPLATES = {
    "items": ITEM_HEADER,
    "basis": BASIS_HEADER,
    "locations": LOC_HEADER,
}


def template_csv(kind):
    return write_csv(TEMPLATES[kind], [])
