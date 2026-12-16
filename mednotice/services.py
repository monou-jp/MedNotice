# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""業務ロジック：版の申請・承認・適用、差し替え作業、掲示状況の判定、警告の集計。"""
import datetime as dt
import re

from peewee import fn

from .models import (
    db, now, today, Setting, Item, ItemVersion, ItemBasis, BasisMaster, Location,
    ItemLocation, Posting, WebTarget, WebPosting, Task, FileAsset,
)


def add_months(d, months):
    y, m = divmod(d.month - 1 + months, 12)
    y += d.year
    m += 1
    import calendar
    last = calendar.monthrange(y, m)[1]
    return dt.date(y, m, min(d.day, last))


_CODE_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z_.\-]{0,39}")


def validate_item_code(code):
    """掲示事項コード。書き出しHTMLのファイル名・版マーカー・アンカーに使うため半角英数と - _ . に限る。"""
    code = (code or "").strip()
    if not _CODE_RE.fullmatch(code) or ".." in code:
        raise ValueError(f"コード「{code}」は使えません。半角英数字と - _ . で40文字以内にしてください（例: K-001）。")
    return code


def validate_url(u):
    """掲載先URL。http(s) のみ（javascript: 等によるスクリプト実行を防ぐ）。"""
    u = (u or "").strip()
    if not re.match(r"^https?://[^\s/]+", u, re.I) or any(c in u for c in "<>\"'\r\n\t "):
        raise ValueError(f"URL「{u}」は使えません。http:// または https:// で始まるURLを入力してください。")
    if len(u) > 1000:
        raise ValueError("URLが長すぎます。")
    return u


def parse_date(s):
    if not s:
        return None
    if isinstance(s, dt.date):
        return s
    s = str(s).strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y%m%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"日付の形式が不正です: {s}")


# ---------------------------------------------------------------- 版のワークフロー

def next_version_no(item):
    n = ItemVersion.select(fn.MAX(ItemVersion.version_no)).where(ItemVersion.item == item).scalar()
    return (n or 0) + 1


def create_version(item, user, title, body, change_summary="", effective_from=None,
                   valid_until=None, pdf_layout="A4P"):
    return ItemVersion.create(
        item=item, version_no=next_version_no(item), title=title, body=body,
        change_summary=change_summary, effective_from=effective_from,
        valid_until=valid_until, pdf_layout=pdf_layout, created_by=user, status="draft",
    )


def submit_version(v, user):
    if v.status not in ("draft", "rejected"):
        raise ValueError("下書きまたは差戻しの版のみ申請できます。")
    v.status = "pending"
    v.submitted_by = user
    v.submitted_at = now()
    v.save()


def approve_version(v, user, effective_from=None, comment=""):
    """承認。適用日が今日以前ならその場で現行版にし、差し替え作業を生成する。"""
    if v.status != "pending":
        raise ValueError("承認待ちの版のみ承認できます。")
    with db.atomic():
        v.effective_from = effective_from or v.effective_from or today()
        v.status = "approved"
        v.decided_by = user
        v.decided_at = now()
        v.decision_comment = comment
        v.save()
        # 承認待ち中に作られた他の承認済み（未適用）版は取下げ扱い
        (ItemVersion.update(status="withdrawn")
         .where((ItemVersion.item == v.item) & (ItemVersion.status == "approved")
                & (ItemVersion.id != v.id)).execute())
        generate_tasks(v)
        item = v.item
        months = item.review_months or Setting.get_int("default_review_months", 12)
        item.next_review_date = add_months(v.effective_from, months)
        item.updated_at = now()
        item.save()
        if v.effective_from <= today():
            promote(v)


def reject_version(v, user, comment):
    if v.status != "pending":
        raise ValueError("承認待ちの版のみ差戻しできます。")
    v.status = "rejected"
    v.decided_by = user
    v.decided_at = now()
    v.decision_comment = comment
    v.save()


def promote(v):
    """承認済みの版を現行版にする。旧現行版は旧版（effective_to を設定）。"""
    with db.atomic():
        (ItemVersion.update(status="superseded", effective_to=v.effective_from)
         .where((ItemVersion.item == v.item) & (ItemVersion.status == "current")
                & (ItemVersion.id != v.id)).execute())
        v.status = "current"
        v.save()


def promote_due_versions():
    """適用日が到来した承認済み版を現行版に切り替える（画面表示時・CLIで呼ぶ）。"""
    n = 0
    for v in ItemVersion.select().where(
            (ItemVersion.status == "approved") & (ItemVersion.effective_from <= today())):
        promote(v)
        n += 1
    return n


def generate_tasks(v):
    item = v.item
    # 旧版向けの未完了作業は取り消す
    (Task.update(status="cancelled", note="新しい版の承認により取消")
     .where((Task.item == item) & (Task.status == "open") & (Task.kind.in_(["onsite", "web"])))
     .execute())
    created = 0
    if item.requires_onsite:
        for link in ItemLocation.select().where(ItemLocation.item == item):
            if not link.location.active:
                continue
            Task.create(kind="onsite", item=item, version=v, location=link.location,
                        due_date=v.effective_from)
            created += 1
    if item.requires_web:
        for t in WebTarget.select().where((WebTarget.item == item) & (WebTarget.active == True)):  # noqa: E712
            Task.create(kind="web", item=item, version=v, web_target=t, due_date=v.effective_from)
            created += 1
    return created


# ---------------------------------------------------------------- 掲示・掲載の記録

def current_posting(item, location):
    return (Posting.select().where((Posting.item == item) & (Posting.location == location)
                                   & (Posting.removed_on.is_null()))
            .order_by(Posting.posted_on.desc()).first())


def current_web_posting(target):
    return (WebPosting.select().where((WebPosting.target == target) & (WebPosting.unpublished_on.is_null()))
            .order_by(WebPosting.published_on.desc()).first())


def post_onsite(item, location, version, on_date, user, note=""):
    with db.atomic():
        (Posting.update(removed_on=on_date)
         .where((Posting.item == item) & (Posting.location == location) & (Posting.removed_on.is_null()))
         .execute())
        return Posting.create(item=item, location=location, version=version, posted_on=on_date,
                              posted_by=user, note=note)


def remove_onsite(item, location, on_date):
    return (Posting.update(removed_on=on_date)
            .where((Posting.item == item) & (Posting.location == location) & (Posting.removed_on.is_null()))
            .execute())


def publish_web(target, version, on_date, user, note=""):
    with db.atomic():
        (WebPosting.update(unpublished_on=on_date)
         .where((WebPosting.target == target) & (WebPosting.unpublished_on.is_null())).execute())
        return WebPosting.create(target=target, version=version, published_on=on_date,
                                 published_by=user, note=note)


def complete_task(task, user, on_date, note=""):
    with db.atomic():
        posting = None
        if task.kind == "onsite":
            posting = post_onsite(task.item, task.location, task.version, on_date, user, note)
        elif task.kind == "web":
            posting = publish_web(task.web_target, task.version, on_date, user, note)
        elif task.kind == "remove":
            if task.location_id:
                remove_onsite(task.item, task.location, on_date)
            if task.web_target_id:
                (WebPosting.update(unpublished_on=on_date)
                 .where((WebPosting.target == task.web_target) & (WebPosting.unpublished_on.is_null()))
                 .execute())
        task.status = "done"
        task.done_by = user
        task.done_at = now()
        task.note = note
        task.save()
        return posting


def create_remove_tasks(item, location=None, reason=""):
    """事項の廃止・場所割当の解除時に、掲示中のものの撤去作業を作る。"""
    q = Posting.select().where((Posting.item == item) & (Posting.removed_on.is_null()))
    if location is not None:
        q = q.where(Posting.location == location)
    n = 0
    for p in q:
        if Task.select().where((Task.kind == "remove") & (Task.item == item) & (Task.location == p.location)
                               & (Task.status == "open")).exists():
            continue
        Task.create(kind="remove", item=item, location=p.location, due_date=today(), note=reason)
        n += 1
    return n


# ---------------------------------------------------------------- 状況判定

class ItemStatus:
    """1事項の掲示状況と警告をまとめて判定する。"""

    def __init__(self, item, ref_date=None):
        self.item = item
        self.d = ref_date or today()
        self.current = item.current_version
        self.pending = (ItemVersion.select().where(
            (ItemVersion.item == item) & (ItemVersion.status.in_(["pending", "approved"])))
            .order_by(ItemVersion.version_no.desc()).first())
        self.onsite = []
        self.web = []
        self.alerts = []   # (level, code, message)
        self._evaluate()

    def _add(self, level, code, msg):
        self.alerts.append((level, code, msg))

    def _evaluate(self):
        it, cur, d = self.item, self.current, self.d
        if not it.active:
            return
        if cur is None:
            self._add("danger", "no_current", "現行版が未登録です")

        # 院内掲示
        links = list(ItemLocation.select(ItemLocation, Location).join(Location)
                     .where(ItemLocation.item == it))
        if it.requires_onsite and not [l for l in links if l.location.active]:
            self._add("warning", "no_location", "院内掲示が必要ですが掲示場所が割り当てられていません")
        for link in links:
            if not link.location.active:
                continue
            p = current_posting(it, link.location)
            if p is None:
                state = "missing"
            elif cur and p.version_id != cur.id:
                state = "old"
            else:
                state = "ok"
            self.onsite.append({"location": link.location, "posting": p, "state": state, "note": link.note})
        if it.requires_onsite:
            miss = [o for o in self.onsite if o["state"] == "missing"]
            old = [o for o in self.onsite if o["state"] == "old"]
            if miss:
                self._add("danger", "onsite_missing",
                          "未掲示の場所: " + "、".join(o["location"].name for o in miss))
            if old:
                self._add("danger", "onsite_old",
                          "旧版を掲示中: " + "、".join(o["location"].name for o in old))

        # Web掲載
        targets = list(WebTarget.select().where((WebTarget.item == it) & (WebTarget.active == True)))  # noqa
        if it.requires_web and not targets:
            self._add("warning", "no_web_target", "Web掲載が必要ですが掲載先URLが登録されていません")
        for t in targets:
            wp = current_web_posting(t)
            if wp is None:
                state = "missing"
            elif cur and wp.version_id != cur.id:
                state = "old"
            else:
                state = "ok"
            self.web.append({"target": t, "posting": wp, "state": state})
            if t.last_check_result in ("missing", "old", "error"):
                label = {"missing": "掲載が見つからない", "old": "旧版の表記を検出", "error": "取得エラー"}
                self._add("warning", "urlcheck_" + t.last_check_result,
                          f"URL点検（{t.last_check_at:%m/%d}）: {label[t.last_check_result]} {t.url}")
        if it.requires_web:
            if [w for w in self.web if w["state"] == "missing"]:
                self._add("danger", "web_missing", "Web未掲載の掲載先があります")
            if [w for w in self.web if w["state"] == "old"]:
                self._add("danger", "web_old", "Webに旧版が掲載されています")

        # 院内とWebの版ずれ
        onsite_vers = {o["posting"].version_id for o in self.onsite if o["posting"]}
        web_vers = {w["posting"].version_id for w in self.web if w["posting"]}
        if onsite_vers and web_vers and onsite_vers != web_vers:
            self._add("danger", "mismatch", "院内掲示とWeb掲載で版が異なります")
        elif len(onsite_vers) > 1:
            self._add("warning", "onsite_mixed", "掲示場所によって掲示している版が異なります")

        # 見直し期限
        remind = Setting.get_int("review_remind_days", 30)
        if it.next_review_date:
            if it.next_review_date < d:
                self._add("danger", "review_overdue", f"定期見直し期限超過（{it.next_review_date:%Y/%m/%d}）")
            elif it.next_review_date <= d + dt.timedelta(days=remind):
                self._add("warning", "review_soon", f"定期見直し期限が近い（{it.next_review_date:%Y/%m/%d}）")

        # 掲示期限（料金・診療時間・担当医表など）
        exp_days = Setting.get_int("expire_remind_days", 14)
        if cur and cur.valid_until:
            if cur.valid_until < d:
                self._add("danger", "expired", f"掲示期限切れ（{cur.valid_until:%Y/%m/%d}まで）")
            elif cur.valid_until <= d + dt.timedelta(days=exp_days):
                self._add("warning", "expiring", f"掲示期限が近い（{cur.valid_until:%Y/%m/%d}まで）")
        elif cur and it.volatile:
            self._add("info", "no_valid_until", "変わりやすい情報ですが掲示期限が未設定です")

        # 根拠との整合
        bases = list(it.bases())
        valid = [b for b in bases if b.is_valid_on(d)]
        if bases and not valid:
            self._add("warning", "basis_expired", "紐づく根拠がすべて適用期間外です（改定・廃止の確認を）")
        if any(b.requires_web for b in valid) and not it.requires_web:
            self._add("warning", "basis_needs_web", "根拠マスタではWeb掲載が必要とされています")
        if any(b.requires_onsite for b in valid) and not it.requires_onsite:
            self._add("warning", "basis_needs_onsite", "根拠マスタでは院内掲示が必要とされています")

        if self.pending:
            self._add("info", "pending", f"{self.pending.label}が{self.pending.status_label}です")

    @property
    def level(self):
        lv = [a[0] for a in self.alerts]
        for x in ("danger", "warning", "info"):
            if x in lv:
                return x
        return "ok"

    @property
    def onsite_summary(self):
        if not self.item.requires_onsite and not self.onsite:
            return ("na", "不要")
        if not self.onsite:
            return ("warning", "場所未設定")
        ok = sum(1 for o in self.onsite if o["state"] == "ok")
        return ("ok" if ok == len(self.onsite) else "danger", f"{ok}/{len(self.onsite)}")

    @property
    def web_summary(self):
        if not self.item.requires_web and not self.web:
            return ("na", "不要")
        if not self.web:
            return ("warning", "URL未登録")
        ok = sum(1 for w in self.web if w["state"] == "ok")
        return ("ok" if ok == len(self.web) else "danger", f"{ok}/{len(self.web)}")


def all_statuses(include_inactive=False):
    q = Item.select().order_by(Item.sort_order, Item.code)
    if not include_inactive:
        q = q.where(Item.active == True)  # noqa: E712
    return [ItemStatus(i) for i in q]


def dashboard_data():
    promote_due_versions()
    sts = all_statuses()
    counts = {"danger": 0, "warning": 0, "ok": 0, "info": 0}
    for s in sts:
        counts[s.level] = counts.get(s.level, 0) + 1
    by_code = {}
    for s in sts:
        for lv, code, msg in s.alerts:
            by_code.setdefault(code, []).append((s, lv, msg))
    open_tasks = (Task.select().where(Task.status == "open")
                  .order_by(Task.due_date, Task.id))
    pending = (ItemVersion.select().where(ItemVersion.status == "pending")
               .order_by(ItemVersion.submitted_at))
    remind = Setting.get_int("inspection_interval_days", 90)
    insp_due = []
    for loc in Location.select().where(Location.active == True).order_by(Location.sort_order, Location.code):  # noqa
        nxt = loc.next_inspection
        if nxt is None or nxt <= today() + dt.timedelta(days=7):
            insp_due.append(loc)
    return {
        "statuses": sts, "counts": counts, "by_code": by_code,
        "open_tasks": list(open_tasks), "pending": list(pending), "inspection_due": insp_due,
        "remind_days": remind,
    }


ALERT_GROUPS = [
    ("onsite_missing", "院内 未掲示"),
    ("onsite_old", "院内 旧版掲示"),
    ("web_missing", "Web 未掲載"),
    ("web_old", "Web 旧版掲載"),
    ("mismatch", "院内とWebの版ずれ"),
    ("expired", "掲示期限切れ"),
    ("expiring", "掲示期限間近"),
    ("review_overdue", "見直し期限超過"),
    ("review_soon", "見直し期限間近"),
    ("no_current", "現行版なし"),
    ("no_location", "掲示場所未設定"),
    ("no_web_target", "掲載先URL未登録"),
    ("basis_needs_web", "根拠上Web掲載が必要"),
    ("basis_needs_onsite", "根拠上院内掲示が必要"),
    ("basis_expired", "根拠の適用期間外"),
    ("onsite_mixed", "場所ごとに版が混在"),
    ("urlcheck_missing", "URL点検：掲載なし"),
    ("urlcheck_old", "URL点検：旧版検出"),
    ("urlcheck_error", "URL点検：取得エラー"),
]


def reminder_text():
    """リマインド用のテキスト（CLI・メール送信で使用）。"""
    data = dashboard_data()
    lines = [f"【{Setting.get_value('hospital_name')}】院内掲示・Web掲載 状況（{today():%Y/%m/%d}）", ""]
    for code, label in ALERT_GROUPS:
        rows = data["by_code"].get(code)
        if not rows:
            continue
        lines.append(f"■ {label}（{len(rows)}件）")
        for s, lv, msg in rows:
            lines.append(f"  - {s.item.code} {s.item.name}：{msg}")
        lines.append("")
    if data["open_tasks"]:
        lines.append(f"■ 未完了の差し替え作業（{len(data['open_tasks'])}件）")
        for t in data["open_tasks"]:
            where = t.location.name if t.location_id else (t.web_target.url if t.web_target_id else "")
            lines.append(f"  - [{t.kind_label}] {t.item.code} {t.item.name} → {where}"
                         f"（期日 {t.due_date or '-'}）")
        lines.append("")
    if data["pending"]:
        lines.append(f"■ 承認待ち（{len(data['pending'])}件）")
        for v in data["pending"]:
            lines.append(f"  - {v.item.code} {v.item.name} {v.label}")
        lines.append("")
    if data["inspection_due"]:
        lines.append(f"■ 点検時期の掲示場所（{len(data['inspection_due'])}件）")
        for loc in data["inspection_due"]:
            lines.append(f"  - {loc.code} {loc.name}（前回 {loc.last_inspected or '未実施'}）")
    if len(lines) <= 2:
        lines.append("要対応事項はありません。")
    return "\n".join(lines)


def send_reminder_mail():
    """院内SMTPが設定されていればリマインドを送る。外部サービスは使わない。"""
    import smtplib
    from email.mime.text import MIMEText
    host = Setting.get_value("smtp_host")
    to = [x.strip() for x in Setting.get_value("remind_to").split(",") if x.strip()]
    if not host or not to:
        return False, "SMTPホストまたは宛先が未設定です"
    msg = MIMEText(reminder_text(), "plain", "utf-8")
    msg["Subject"] = "【院内掲示管理】要対応事項のお知らせ"
    msg["From"] = Setting.get_value("smtp_from") or "mednotice@localhost"
    msg["To"] = ", ".join(to)
    with smtplib.SMTP(host, Setting.get_int("smtp_port", 25), timeout=20) as s:
        s.send_message(msg)
    return True, f"{len(to)}件に送信しました"
