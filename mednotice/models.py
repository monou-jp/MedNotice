# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""データモデル（peewee + SQLite）。

テーブルの考え方
- BasisMaster   : 掲示の「根拠」マスタ（施設基準・法令・通知・院内規程）。版＝適用期間を持つ
- Item          : 掲示事項（台帳の1行）。院内掲示・Web掲載の要否、担当部署、見直し周期
- ItemVersion   : 掲示内容の版（本文・PDF・画像）。申請→承認で「現行版」になる
- Location      : 院内の掲示場所
- ItemLocation  : 「この事項はこの場所に掲示すべき」という割当
- Posting       : 院内掲示の実績（どの版を、どこに、いつからいつまで）
- WebTarget     : Web掲載先（URL）
- WebPosting    : Web掲載の実績（どの版を、どのURLに、いつからいつまで）
- Task          : 改定承認時に自動生成される差し替え作業（院内／Web）
- Inspection    : 掲示場所ごとの定期点検
- FileAsset     : 添付（版のPDF・画像、掲示写真、点検写真）
- AuditLog      : 操作ログ・閲覧ログ
"""
import datetime as dt
import secrets

from peewee import (
    SqliteDatabase, Model, CharField, TextField, IntegerField, BooleanField,
    DateField, DateTimeField, ForeignKeyField, AutoField,
)

from . import config

db = SqliteDatabase(
    str(config.DB_PATH),
    pragmas={
        "journal_mode": "wal",
        "foreign_keys": 1,
        "busy_timeout": 5000,
        "synchronous": "normal",
    },
)


def now():
    return dt.datetime.now().replace(microsecond=0)


def today():
    return dt.date.today()


class BaseModel(Model):
    class Meta:
        database = db


# ---------------------------------------------------------------- 設定・組織

class Setting(BaseModel):
    key = CharField(primary_key=True)
    value = TextField(default="")

    DEFAULTS = {
        "hospital_name": "（病院名未設定）",
        "hospital_short": "",
        "web_base_url": "",
        "review_remind_days": "30",       # 見直し期限の何日前から警告するか
        "expire_remind_days": "14",       # 掲示期限の何日前から警告するか
        "default_review_months": "12",    # 新規事項の見直し周期（月）初期値
        "inspection_interval_days": "90", # 掲示場所の点検周期（日）初期値
        "url_check_enabled": "0",         # 掲載先URL点検（外部アクセス）を許可
        "url_check_proxy": "",            # 例: http://proxy.hospital.local:8080
        "url_check_timeout": "10",
        "api_token": "",
        "require_photo_on_replace": "0",  # 差し替え完了時に写真を必須にする
        "forbid_self_approval": "0",      # 自分が作成・申請した版の承認を禁止する
        "smtp_host": "",                  # 院内メールサーバ（リマインド送信、任意）
        "smtp_port": "25",
        "smtp_from": "",
        "remind_to": "",                  # カンマ区切り
        "setup_done": "0",
        "demo_last_reset": "",
    }

    @classmethod
    def get_value(cls, key):
        row = cls.get_or_none(cls.key == key)
        if row is None:
            return cls.DEFAULTS.get(key, "")
        return row.value

    @classmethod
    def get_int(cls, key, default=0):
        try:
            return int(cls.get_value(key))
        except (TypeError, ValueError):
            return default

    @classmethod
    def get_bool(cls, key):
        return cls.get_value(key) == "1"

    @classmethod
    def set_value(cls, key, value):
        cls.insert(key=key, value=str(value)).on_conflict_replace().execute()


class Department(BaseModel):
    id = AutoField()
    name = CharField(unique=True)
    sort_order = IntegerField(default=0)
    active = BooleanField(default=True)


ROLES = [
    ("viewer", "閲覧"),
    ("poster", "掲示担当"),     # 差し替え・点検・写真登録
    ("editor", "編集"),         # 台帳・版の作成、改定申請、Web掲載管理
    ("approver", "承認"),       # 改定承認
    ("admin", "管理者"),        # マスタ・ユーザー・設定・バックアップ
]
ROLE_LABELS = dict(ROLES)
ROLE_RANK = {r: i for i, (r, _) in enumerate(ROLES)}


class User(BaseModel):
    id = AutoField()
    username = CharField(unique=True)
    display_name = CharField()
    password_hash = CharField()
    role = CharField(default="viewer")
    department = ForeignKeyField(Department, null=True, on_delete="SET NULL")
    email = CharField(default="")
    active = BooleanField(default=True)
    failed_count = IntegerField(default=0)
    locked_until = DateTimeField(null=True)
    must_change_password = BooleanField(default=False)
    last_login_at = DateTimeField(null=True)
    created_at = DateTimeField(default=now)

    def has_role(self, role):
        return ROLE_RANK.get(self.role, -1) >= ROLE_RANK[role]

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > now())

    @property
    def role_label(self):
        return ROLE_LABELS.get(self.role, self.role)


class Session(BaseModel):
    token = CharField(primary_key=True)
    user = ForeignKeyField(User, on_delete="CASCADE")
    csrf = CharField()
    created_at = DateTimeField(default=now)
    expires_at = DateTimeField()
    ip = CharField(default="")

    @staticmethod
    def new_token():
        return secrets.token_urlsafe(32)


# ---------------------------------------------------------------- 根拠マスタ

BASIS_CATEGORIES = ["施設基準", "診療報酬", "法令", "通知・事務連絡", "院内規程", "その他"]


class BasisMaster(BaseModel):
    """掲示の根拠。改定時は新しい行を作り、旧行の valid_to を締める（履歴を残す）。
    lineage_code が同じ行が同じ根拠の版の系列。"""
    id = AutoField()
    lineage_code = CharField(index=True)          # 例: BASIS-001（版をまたいで共通）
    category = CharField(default="施設基準")
    title = CharField()                            # 例: 入院基本料等に関する事項の掲示
    reference = CharField(default="")              # 告示・通知番号、規程名など
    requirement = TextField(default="")            # 掲示義務の内容（要約）
    requires_onsite = BooleanField(default=True)
    requires_web = BooleanField(default=False)
    valid_from = DateField(null=True)
    valid_to = DateField(null=True)                # null=現在も有効
    is_sample = BooleanField(default=False)        # 初期投入のサンプル（要確認）
    source_system = CharField(default="")          # 施設基準管理システム等から取込んだ場合
    note = TextField(default="")
    created_at = DateTimeField(default=now)
    updated_at = DateTimeField(default=now)

    def is_valid_on(self, d=None):
        d = d or today()
        if self.valid_from and d < self.valid_from:
            return False
        if self.valid_to and d > self.valid_to:
            return False
        return True


# ---------------------------------------------------------------- 掲示事項・版

ITEM_CATEGORIES = ["施設基準", "診療報酬", "法令", "病院方針", "診療案内", "料金", "その他"]


class Item(BaseModel):
    id = AutoField()
    code = CharField(unique=True)                  # 例: K-001
    name = CharField()
    category = CharField(default="施設基準")
    description = TextField(default="")
    department = ForeignKeyField(Department, null=True, on_delete="SET NULL")
    requires_onsite = BooleanField(default=True)
    requires_web = BooleanField(default=False)
    volatile = BooleanField(default=False)          # 料金・診療時間・担当医表など変わりやすい
    review_months = IntegerField(default=12)
    next_review_date = DateField(null=True)
    active = BooleanField(default=True)
    retired_at = DateField(null=True)
    sort_order = IntegerField(default=0)
    web_anchor = CharField(default="")             # HTML書き出し時のアンカーID
    created_at = DateTimeField(default=now)
    updated_at = DateTimeField(default=now)

    @property
    def current_version(self):
        return (ItemVersion.select()
                .where((ItemVersion.item == self) & (ItemVersion.status == "current"))
                .order_by(ItemVersion.version_no.desc()).first())

    @property
    def anchor(self):
        return self.web_anchor or ("item-" + self.code.lower().replace(" ", "-"))

    def bases(self):
        return (BasisMaster.select().join(ItemBasis)
                .where(ItemBasis.item == self).order_by(BasisMaster.category, BasisMaster.title))


class ItemBasis(BaseModel):
    item = ForeignKeyField(Item, backref="basis_links", on_delete="CASCADE")
    basis = ForeignKeyField(BasisMaster, backref="item_links", on_delete="CASCADE")

    class Meta:
        indexes = ((("item", "basis"), True),)


VERSION_STATUS = {
    "draft": "下書き",
    "pending": "承認待ち",
    "approved": "承認済(適用待ち)",
    "current": "現行版",
    "superseded": "旧版",
    "rejected": "差戻し",
    "withdrawn": "取下げ",
}


class ItemVersion(BaseModel):
    id = AutoField()
    item = ForeignKeyField(Item, backref="versions", on_delete="CASCADE")
    version_no = IntegerField()
    title = CharField()                            # 掲示物の見出し
    body = TextField(default="")                   # 簡易記法（見出し・箇条書き・表）
    status = CharField(default="draft", index=True)
    change_summary = TextField(default="")         # 改定内容・理由
    effective_from = DateField(null=True)          # 適用（掲示）開始予定日
    effective_to = DateField(null=True)            # 次版に置き換わった日
    valid_until = DateField(null=True)             # 掲示期限（料金・担当医表など）
    pdf_layout = CharField(default="A4P")          # A4P/A4L/A3P/A3L
    created_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    created_at = DateTimeField(default=now)
    submitted_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    submitted_at = DateTimeField(null=True)
    decided_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    decided_at = DateTimeField(null=True)
    decision_comment = TextField(default="")

    class Meta:
        indexes = ((("item", "version_no"), True),)

    @property
    def status_label(self):
        return VERSION_STATUS.get(self.status, self.status)

    @property
    def label(self):
        return f"第{self.version_no}版"

    @property
    def marker(self):
        """Web書き出しHTMLに埋め込む版識別子。URL点検で照合する。"""
        return f"mednotice:{self.item.code}:v{self.version_no}"

    def files(self):
        return FileAsset.select().where(
            (FileAsset.owner_type == "version") & (FileAsset.owner_id == self.id)
        ).order_by(FileAsset.id)


# ---------------------------------------------------------------- 院内掲示

class Location(BaseModel):
    id = AutoField()
    code = CharField(unique=True)                  # 例: L-01
    name = CharField()                             # 例: 外来待合（1F）
    area = CharField(default="")                   # 外来/病棟/受付/その他
    floor = CharField(default="")
    department = ForeignKeyField(Department, null=True, on_delete="SET NULL")
    inspection_days = IntegerField(default=90)
    last_inspected = DateField(null=True)
    note = TextField(default="")
    active = BooleanField(default=True)
    sort_order = IntegerField(default=0)

    @property
    def next_inspection(self):
        if not self.last_inspected:
            return None
        return self.last_inspected + dt.timedelta(days=self.inspection_days or 90)


class ItemLocation(BaseModel):
    item = ForeignKeyField(Item, backref="location_links", on_delete="CASCADE")
    location = ForeignKeyField(Location, backref="item_links", on_delete="CASCADE")
    note = CharField(default="")                   # 掲示位置メモ（例: 掲示板左上）

    class Meta:
        indexes = ((("item", "location"), True),)


class Posting(BaseModel):
    """院内掲示の実績。removed_on が null の行が現在掲示中。"""
    id = AutoField()
    item = ForeignKeyField(Item, backref="postings", on_delete="CASCADE")
    location = ForeignKeyField(Location, backref="postings", on_delete="CASCADE")
    version = ForeignKeyField(ItemVersion, backref="postings", on_delete="CASCADE")
    posted_on = DateField()
    removed_on = DateField(null=True)
    posted_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    note = TextField(default="")
    created_at = DateTimeField(default=now)

    def photos(self):
        return FileAsset.select().where(
            (FileAsset.owner_type == "posting") & (FileAsset.owner_id == self.id))


# ---------------------------------------------------------------- Web掲載

class WebTarget(BaseModel):
    id = AutoField()
    item = ForeignKeyField(Item, backref="web_targets", on_delete="CASCADE")
    url = CharField()
    label = CharField(default="")                  # 例: 院内掲示事項ページ
    check_keyword = CharField(default="")          # URL点検で探す文字列（未指定なら版マーカー→見出し）
    active = BooleanField(default=True)
    last_check_at = DateTimeField(null=True)
    last_check_result = CharField(default="")      # ok/old/keyword/missing/error/skipped
    last_check_detail = TextField(default="")
    created_at = DateTimeField(default=now)


class WebPosting(BaseModel):
    id = AutoField()
    target = ForeignKeyField(WebTarget, backref="postings", on_delete="CASCADE")
    version = ForeignKeyField(ItemVersion, backref="web_postings", on_delete="CASCADE")
    published_on = DateField()
    unpublished_on = DateField(null=True)
    published_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    note = TextField(default="")
    created_at = DateTimeField(default=now)


# ---------------------------------------------------------------- 差し替え作業・点検

class Task(BaseModel):
    """改定承認時に生成される差し替え作業。kind=onsite は location、kind=web は web_target を持つ。
    kind=remove は掲示終了（事項の廃止・場所割当の解除）時の撤去作業。"""
    id = AutoField()
    kind = CharField()                             # onsite / web / remove
    item = ForeignKeyField(Item, backref="tasks", on_delete="CASCADE")
    version = ForeignKeyField(ItemVersion, null=True, backref="tasks", on_delete="CASCADE")
    location = ForeignKeyField(Location, null=True, on_delete="CASCADE", backref="tasks")
    web_target = ForeignKeyField(WebTarget, null=True, on_delete="CASCADE", backref="tasks")
    due_date = DateField(null=True)
    status = CharField(default="open", index=True) # open / done / cancelled
    done_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    done_at = DateTimeField(null=True)
    note = TextField(default="")
    created_at = DateTimeField(default=now)

    @property
    def kind_label(self):
        return {"onsite": "院内掲示", "web": "Web掲載", "remove": "撤去"}.get(self.kind, self.kind)


class Inspection(BaseModel):
    id = AutoField()
    location = ForeignKeyField(Location, backref="inspections", on_delete="CASCADE")
    inspected_on = DateField()
    inspector = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    overall = CharField(default="ok")              # ok / ng
    note = TextField(default="")
    created_at = DateTimeField(default=now)

    def photos(self):
        return FileAsset.select().where(
            (FileAsset.owner_type == "inspection") & (FileAsset.owner_id == self.id))


INSPECTION_RESULTS = {
    "ok": "適正",
    "missing": "未掲示",
    "old": "旧版が掲示",
    "damaged": "破損・汚損・見えにくい",
    "extra": "不要な掲示あり",
}


class InspectionResult(BaseModel):
    inspection = ForeignKeyField(Inspection, backref="results", on_delete="CASCADE")
    item = ForeignKeyField(Item, on_delete="CASCADE", backref="+")
    expected_version = ForeignKeyField(ItemVersion, null=True, on_delete="SET NULL", backref="+")
    result = CharField(default="ok")
    note = CharField(default="")

    @property
    def result_label(self):
        return INSPECTION_RESULTS.get(self.result, self.result)


# ---------------------------------------------------------------- 添付・監査

class FileAsset(BaseModel):
    id = AutoField()
    owner_type = CharField(index=True)             # version / posting / inspection / task
    owner_id = IntegerField(index=True)
    original_name = CharField()
    stored_name = CharField(unique=True)
    mime = CharField(default="application/octet-stream")
    size = IntegerField(default=0)
    sha256 = CharField(default="")
    uploaded_by = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    uploaded_at = DateTimeField(default=now)

    @property
    def is_image(self):
        return self.mime.startswith("image/")

    @property
    def is_pdf(self):
        return self.mime == "application/pdf"


class AuditLog(BaseModel):
    id = AutoField()
    ts = DateTimeField(default=now, index=True)
    user = ForeignKeyField(User, null=True, on_delete="SET NULL", backref="+")
    username = CharField(default="")               # ユーザー削除後も残すため
    action = CharField(index=True)                 # view / create / update / delete / login ...
    target_type = CharField(default="")
    target_id = CharField(default="")
    summary = TextField(default="")
    ip = CharField(default="")


ALL_MODELS = [
    Setting, Department, User, Session, BasisMaster, Item, ItemBasis, ItemVersion,
    Location, ItemLocation, Posting, WebTarget, WebPosting, Task, Inspection,
    InspectionResult, FileAsset, AuditLog,
]


def _add_missing_columns():
    """バージョンアップで列が増えた場合に、既存DB（古いバックアップからの復元を含む）へ列を追加する。
    列の削除・型変更は行わない（データを失わないため）。追加する列は null 可または既定値ありにすること。"""
    from playhouse.migrate import SqliteMigrator, migrate
    migrator = SqliteMigrator(db)
    ops = []
    for model in ALL_MODELS:
        table = model._meta.table_name
        existing = {c.name for c in db.get_columns(table)}
        for field in model._meta.sorted_fields:
            if field.column_name in existing:
                continue
            if not field.null and field.default is None:
                raise RuntimeError(f"{table}.{field.column_name} を既存DBに追加できません（null可か既定値が必要）")
            ops.append(migrator.add_column(table, field.column_name, field))
    if ops:
        with db.atomic():
            migrate(*ops)


def init_db():
    db.connect(reuse_if_open=True)
    db.create_tables(ALL_MODELS, safe=True)
    _add_missing_columns()
