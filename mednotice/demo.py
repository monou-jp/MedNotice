# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""デモ用ダミーデータの投入とリセット。

公開デモサイトでは MEDNOTICE_DEMO=1 で起動すると、
MEDNOTICE_DEMO_RESET_HOURS ごとにアクセス時に自動でこのデータへ戻る。
日付はすべて「今日」からの相対で作るので、いつリセットしても状況が再現される。
"""
import datetime as dt
import shutil
import struct
import zlib

from . import config
from .auth import hash_password
from .models import (
    db, ALL_MODELS, Setting, Department, User, BasisMaster, Item, ItemBasis, ItemVersion,
    Location, ItemLocation, Posting, WebTarget, WebPosting, Task, Inspection, InspectionResult,
    AuditLog, today, now,
)
from .samples import SAMPLE_BASIS, SAMPLE_NOTE
from . import files, services

DEMO_PASSWORD = "demo-pass-2026"
DEMO_USERS = [
    ("admin", "管理 太郎", "admin", "総務課"),
    ("shonin", "承認 花子（事務部長）", "approver", "総務課"),
    ("iji", "医事 一郎（施設基準担当）", "editor", "医事課"),
    ("koho", "広報 美咲（HP担当）", "editor", "総務課"),
    ("kango", "看護 さくら（病棟掲示担当）", "poster", "看護部"),
    ("etsuran", "閲覧 次郎", "viewer", "医療安全管理室"),
]


def _png(color=(200, 220, 235), w=320, h=200, stripe=(11, 79, 108)):
    """依存ライブラリなしで簡単なPNG（掲示写真のダミー）を作る。"""
    rows = b""
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            if y < 18 or (40 < y < 46 and 30 < x < w - 30) or (60 < y < 64 and 30 < x < w - 80) \
                    or (75 < y < 79 and 30 < x < w - 60) or (90 < y < 94 and 30 < x < w - 100):
                row += bytes(stripe)
            elif 110 < y < 180 and 30 < x < w - 30 and ((x - 30) // 52 + (y - 110) // 18) % 2 == 0:
                row += bytes((235, 240, 244))
            else:
                row += bytes(color)
        rows += bytes(row)

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def wipe():
    db.connect(reuse_if_open=True)
    db.drop_tables(ALL_MODELS, safe=True)
    db.create_tables(ALL_MODELS, safe=True)
    if config.UPLOAD_DIR.exists():
        shutil.rmtree(config.UPLOAD_DIR)
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def load_sample_basis(lineage_prefix=""):
    created = 0
    for code, cat, title, ref, req, onsite, web, vf in SAMPLE_BASIS:
        code = lineage_prefix + code
        if BasisMaster.select().where(BasisMaster.lineage_code == code).exists():
            continue
        BasisMaster.create(lineage_code=code, category=cat, title=title, reference=ref,
                           requirement=req, requires_onsite=onsite, requires_web=web,
                           valid_from=vf, is_sample=True, note=SAMPLE_NOTE)
        created += 1
    return created


def seed():
    T = today()
    d = lambda n: T + dt.timedelta(days=n)  # noqa: E731

    S = Setting.set_value
    S("hospital_name", "みらい市民病院（デモ）")
    S("hospital_short", "みらい市民病院")
    S("web_base_url", "https://www.example.jp")
    S("setup_done", "1")
    S("demo_last_reset", now().isoformat())
    S("demo_data", "1")  # デモデータであることの印（本番DBを自動リセットしないための確認に使う）
    S("api_token", "demo-api-token")

    depts = {}
    for i, n in enumerate(["医事課", "総務課", "看護部", "薬剤部", "栄養管理科", "医療安全管理室", "感染対策室"]):
        depts[n] = Department.create(name=n, sort_order=i)

    users = {}
    for un, name, role, dep in DEMO_USERS:
        users[un] = User.create(username=un, display_name=name, role=role, department=depts[dep],
                                password_hash=hash_password(DEMO_PASSWORD))

    load_sample_basis()
    # 根拠マスタの版の例：B-WEB に経過措置期間中の旧版を追加
    BasisMaster.create(lineage_code="B-WEB", category="診療報酬", title="書面掲示事項のウェブサイト掲載（経過措置期間）",
                       reference="令和6年度診療報酬改定", requirement="経過措置期間中。ウェブサイト掲載の準備を進める。",
                       requires_onsite=False, requires_web=True, valid_from=dt.date(2024, 6, 1),
                       valid_to=dt.date(2025, 5, 31), is_sample=True, note=SAMPLE_NOTE)
    B = {b.lineage_code: b for b in BasisMaster.select().where(BasisMaster.valid_to.is_null())}

    locs = {}
    for i, (code, name, area, floor, dep) in enumerate([
        ("L-01", "正面玄関", "共用", "1F", "総務課"),
        ("L-02", "総合受付・初診受付", "外来", "1F", "医事課"),
        ("L-03", "外来待合（内科・小児科）", "外来", "1F", "医事課"),
        ("L-04", "会計・入退院窓口", "外来", "1F", "医事課"),
        ("L-05", "2F外来待合（外科・整形外科）", "外来", "2F", "医事課"),
        ("L-06", "3F東病棟 デイルーム", "病棟", "3F", "看護部"),
        ("L-07", "4F西病棟 デイルーム", "病棟", "4F", "看護部"),
        ("L-08", "救急外来 待合", "救急", "1F", "看護部"),
    ]):
        locs[code] = Location.create(code=code, name=name, area=area, floor=floor, department=depts[dep],
                                     inspection_days=90, sort_order=i,
                                     last_inspected=d(-100) if code in ("L-05", "L-08") else d(-30))

    WEB = "https://www.example.jp/keiji/keiji.html"

    def item(code, name, cat, dep, bases, loc_codes, web=True, onsite=True, volatile=False,
             review=12, next_review=None, sort=0, desc=""):
        it = Item.create(code=code, name=name, category=cat, department=depts[dep], requires_onsite=onsite,
                         requires_web=web, volatile=volatile, review_months=review,
                         next_review_date=next_review, sort_order=sort, description=desc)
        for bc in bases:
            ItemBasis.create(item=it, basis=B[bc])
        for lc in loc_codes:
            ItemLocation.create(item=it, location=locs[lc])
        if web:
            WebTarget.create(item=it, url=f"{WEB}#{it.anchor}", label="院内掲示事項ページ")
        return it

    def version(it, no, title, body, status, eff, user="iji", valid_until=None, summary="", layout="A4P"):
        v = ItemVersion.create(item=it, version_no=no, title=title, body=body, status=status,
                               effective_from=eff, valid_until=valid_until, change_summary=summary,
                               created_by=users[user], created_at=now() - dt.timedelta(days=max(0, (T - eff).days)),
                               submitted_by=users[user], submitted_at=now() - dt.timedelta(days=max(0, (T - eff).days)),
                               decided_by=users["shonin"] if status not in ("draft", "pending") else None,
                               decided_at=now() - dt.timedelta(days=max(0, (T - eff).days)) if status not in ("draft", "pending") else None,
                               pdf_layout=layout)
        return v

    def post_all(it, v, on, user="kango", except_locs=()):
        for link in it.location_links:
            if link.location.code in except_locs:
                continue
            Posting.create(item=it, location=link.location, version=v, posted_on=on, posted_by=users[user])
        for t in it.web_targets:
            WebPosting.create(target=t, version=v, published_on=on, published_by=users["koho"])

    ALL_OUT = ["L-02", "L-03", "L-04", "L-05"]
    WARDS = ["L-06", "L-07"]

    # 1. 施設基準の届出状況（正常）
    it = item("K-001", "届出施設基準の一覧", "施設基準", "医事課", ["B-SHISETSU", "B-WEB"], ALL_OUT, sort=1,
              next_review=d(180))
    v = version(it, 1, "当院が届け出ている施設基準について", """当院は、厚生局長に次の施設基準等の届出を行っています。

## 基本診療料
- 急性期一般入院料4
- 診療録管理体制加算2
- 医師事務作業補助体制加算1（50対1）
- 医療安全対策加算1
- 感染対策向上加算2

## 特掲診療料
- がん性疼痛緩和指導管理料
- 薬剤管理指導料
- CT撮影及びMRI撮影
- 脳血管疾患等リハビリテーション料（II）

!! 掲載内容はデモ用のダミーです。""", "superseded", d(-400))
    v.effective_to = d(-120); v.save()
    v2 = version(it, 2, "当院が届け出ている施設基準について", v.body.replace("- 感染対策向上加算2", "- 感染対策向上加算2\n- 指導強化加算\n- 連携強化加算"),
                 "current", d(-120), summary="感染対策向上加算の関連加算を追加")
    for link in it.location_links:
        Posting.create(item=it, location=link.location, version=v, posted_on=d(-400), removed_on=d(-118), posted_by=users["iji"])
    post_all(it, v2, d(-118), user="iji")
    for t in it.web_targets:
        WebPosting.create(target=t, version=v, published_on=d(-400), unpublished_on=d(-118), published_by=users["koho"])
    WebPosting.update(published_on=d(-117)).where(WebPosting.version == v2).execute()

    # 2. 病棟の看護職員配置（3F は旧版のまま → 警告）
    it = item("K-002", "入院基本料に関する事項（看護職員配置）", "施設基準", "看護部", ["B-NYUIN"], WARDS, sort=2,
              review=6, next_review=d(60), desc="毎月の配置状況に応じて病棟ごとに掲示")
    v1 = version(it, 1, "入院基本料に関する事項", """当病棟では、1日に13人以上の看護職員（看護師及び准看護師）が勤務しています。

| 時間帯 | 看護職員1人あたりの受け持ち患者数 |
|---|---|
| 8:30〜17:00 | 5人以内 |
| 17:00〜翌0:30 | 14人以内 |
| 0:30〜8:30 | 14人以内 |

!! 掲載内容はデモ用のダミーです。""", "superseded", d(-200), user="kango")
    v1.effective_to = d(-20); v1.save()
    v2 = version(it, 2, "入院基本料に関する事項", v1.body.replace("5人以内", "6人以内"), "current", d(-20), user="kango",
                 summary="日勤帯の配置人数の変更に伴う修正")
    Posting.create(item=it, location=locs["L-06"], version=v1, posted_on=d(-200), posted_by=users["kango"])
    Posting.create(item=it, location=locs["L-07"], version=v1, posted_on=d(-200), removed_on=d(-18), posted_by=users["kango"])
    Posting.create(item=it, location=locs["L-07"], version=v2, posted_on=d(-18), posted_by=users["kango"])
    for t in it.web_targets:
        WebPosting.create(target=t, version=v2, published_on=d(-19), published_by=users["koho"])
    Task.create(kind="onsite", item=it, version=v2, location=locs["L-06"], due_date=d(-20))
    Task.create(kind="onsite", item=it, version=v2, location=locs["L-07"], due_date=d(-20), status="done",
                done_by=users["kango"], done_at=now() - dt.timedelta(days=18))

    # 3. 明細書（正常）
    it = item("K-003", "明細書の発行状況", "診療報酬", "医事課", ["B-MEISAI", "B-WEB"], ["L-02", "L-04"], sort=3,
              review=12, next_review=d(250))
    v = version(it, 1, "個別の診療報酬の算定項目の分かる明細書の発行について", """当院では、医療の透明化や患者様への情報提供を積極的に推進していく観点から、領収証の発行の際に、個別の診療報酬の算定項目の分かる明細書を無料で発行しております。

また、公費負担医療の受給者で医療費の自己負担のない方についても、明細書を無料で発行しております。

なお、明細書には使用した薬剤の名称や行われた検査の名称が記載されるものですので、その点をご理解いただき、ご家族の方が代理で会計を行う場合のその代理の方への発行も含めて、明細書の発行を希望されない方は、会計窓口にてその旨お申し出ください。""", "current", d(-300))
    post_all(it, v, d(-298))

    # 4. 保険外負担（Web が旧版 → 院内とWebの版ずれ）
    it = item("K-004", "保険外負担（文書料・室料等）", "料金", "医事課", ["B-HOKENGAI", "B-WEB"], ["L-02", "L-04"],
              volatile=True, sort=4, review=12, next_review=d(200))
    body1 = """療養の給付と直接関係ないサービス等について、実費をご負担いただいております。

| 項目 | 料金（税込） |
|---|---|
| 診断書（当院様式） | 3,300円 |
| 診断書（保険会社様式） | 5,500円 |
| 個室（1日あたり） | 6,600円 |
| 証明書 | 2,200円 |

!! 掲載内容はデモ用のダミーです。"""
    v1 = version(it, 1, "保険外負担に関する事項", body1, "superseded", d(-500), valid_until=d(-40))
    v1.effective_to = d(-45); v1.save()
    v2 = version(it, 2, "保険外負担に関する事項", body1.replace("6,600円", "7,700円"), "current", d(-45),
                 valid_until=d(320), summary="個室料金の改定")
    for lc in ["L-02", "L-04"]:
        Posting.create(item=it, location=locs[lc], version=v1, posted_on=d(-500), removed_on=d(-44), posted_by=users["iji"])
        Posting.create(item=it, location=locs[lc], version=v2, posted_on=d(-44), posted_by=users["iji"])
    for t in it.web_targets:
        WebPosting.create(target=t, version=v1, published_on=d(-500), published_by=users["koho"])
        Task.create(kind="web", item=it, version=v2, web_target=t, due_date=d(-45))

    # 5. 入院時食事療養（正常、Web不要の病棟のみ…ではなく両方）
    it = item("K-005", "入院時食事療養", "診療報酬", "栄養管理科", ["B-SHOKUJI", "B-WEB"], WARDS + ["L-04"], sort=5,
              next_review=d(20))
    v = version(it, 1, "入院時食事療養について", """当院は、入院時食事療養（I）の届出を行っており、管理栄養士によって管理された食事を適時（夕食については午後6時以降）、適温で提供しています。

- 朝食 7:30
- 昼食 12:00
- 夕食 18:00

!! 掲載内容はデモ用のダミーです。""", "current", d(-340), user="iji")
    post_all(it, v, d(-338))

    # 6. 医療DX（改定申請中）
    it = item("K-006", "医療DX推進体制・医療情報取得", "施設基準", "医事課", ["B-DX", "B-WEB"], ALL_OUT + ["L-01"], sort=6,
              next_review=d(-10))
    v = version(it, 1, "医療DX推進体制整備について", """当院は、医療DXを推進して質の高い医療を提供できるよう、次の取組を行っています。

- オンライン資格確認により取得した診療情報を、診察室等で閲覧・活用しています。
- マイナ保険証の利用を促進しています。
- 電子処方箋の発行に向けた体制を整備しています。

!! 掲載内容はデモ用のダミーです。""", "current", d(-380))
    post_all(it, v, d(-378))
    version(it, 2, "医療DX推進体制整備について", v.body.replace("発行に向けた体制を整備しています", "発行を開始しました")
            + "\n- 電子カルテ情報共有サービスへの対応を進めています。", "pending", d(7),
            summary="電子処方箋の運用開始に伴う記載変更")

    # 7. 後発医薬品（承認済・来週から適用）
    it = item("K-007", "後発医薬品・一般名処方", "診療報酬", "薬剤部", ["B-GENERIC", "B-WEB"], ["L-03", "L-05"], sort=7,
              next_review=d(90))
    v = version(it, 1, "後発医薬品（ジェネリック医薬品）の使用について", """当院では、後発医薬品の使用に積極的に取り組んでいます。

医薬品の供給不足等が発生した場合に、治療計画の見直し等、適切な対応ができる体制を整備しています。

一般名処方（有効成分をもとに処方箋を発行すること）を行う場合があります。ご不明な点は薬剤部までお尋ねください。""", "current", d(-250), user="iji")
    post_all(it, v, d(-248))
    v2 = version(it, 2, "後発医薬品（ジェネリック医薬品）の使用について",
                 v.body + "\n\n!! 一部医薬品の出荷調整に伴い、処方内容を変更させていただく場合があります。",
                 "approved", d(5), summary="出荷調整に関する案内を追記")
    services.generate_tasks(v2)

    # 8. 外来担当医表（掲示期限切れ）
    it = item("K-008", "外来担当医表", "診療案内", "医事課", ["R-HOURS"], ["L-02", "L-03", "L-05"], volatile=True,
              review=1, next_review=d(-5), sort=8)
    v = version(it, 3, "外来担当医表（デモ）", """| 診療科 | 月 | 火 | 水 | 木 | 金 |
|---|---|---|---|---|---|
| 内科 | 山田 | 佐藤 | 山田 | 鈴木 | 佐藤 |
| 外科 | 高橋 | − | 高橋 | − | 伊藤 |
| 整形外科 | 渡辺 | 渡辺 | − | 中村 | 渡辺 |
| 小児科 | 小林 | 小林 | 小林 | − | 小林 |

!! 担当医は都合により変更になる場合があります。（デモ用のダミーです）""", "current", d(-35), valid_until=d(-4), layout="A4L")
    post_all(it, v, d(-34))

    # 9. 診療時間（医療法）
    it = item("K-009", "管理者氏名・診療日時", "法令", "総務課", ["B-IRYOHO"], ["L-01", "L-02"], web=False, sort=9,
              next_review=d(150))
    v = version(it, 1, "病院長・診療日時のご案内", """## 管理者
病院長　門王 太郎（デモ）

## 診療日・受付時間
- 月曜日〜金曜日　8:30〜11:30
- 土曜日（第1・第3）　8:30〜11:00

## 休診日
土曜日（第2・第4・第5）、日曜日、祝日、年末年始（12月29日〜1月3日）

!! 救急の方は24時間受け付けています。""", "current", d(-200), user="koho")
    post_all(it, v, d(-198), user="koho")

    # 10. 個人情報の利用目的
    it = item("K-010", "個人情報の利用目的", "法令", "総務課", ["B-KOJIN"], ["L-02", "L-06", "L-07"], sort=10,
              next_review=d(300))
    v = version(it, 1, "患者さまの個人情報の利用目的について", """当院では、患者さまの個人情報を次の目的で利用いたします。

## 院内での利用
- 患者さまに提供する医療サービス
- 医療保険事務
- 入退院等の病棟管理
- 医療の質の向上を目的とした院内症例研究

## 院外への情報提供としての利用
- 他の医療機関・薬局・訪問看護ステーション等との連携
- 審査支払機関へのレセプトの提出

上記のうち同意しがたい事項がある場合は、その旨を窓口までお申し出ください。""", "current", d(-420), user="koho")
    post_all(it, v, d(-418), user="koho")

    # 11. 医療安全・感染対策（院内規程）— 場所1か所が未掲示
    it = item("K-011", "医療安全管理指針・院内感染対策指針", "病院方針", "医療安全管理室", ["R-ANZEN", "R-KANSEN"],
              ["L-02", "L-08"], sort=11, next_review=d(110))
    v = version(it, 1, "医療安全管理指針・院内感染対策指針の閲覧について", """当院の医療安全管理指針および院内感染対策指針は、患者さま・ご家族さまがいつでも閲覧できます。

ご希望の方は総合受付にお申し出ください。ホームページでも公開しています。""", "current", d(-150), user="iji")
    post_all(it, v, d(-148), except_locs=("L-08",))

    # 12. 敷地内禁煙（下書き中・新規）
    it = item("K-012", "敷地内禁煙", "病院方針", "総務課", ["R-KINEN"], ["L-01", "L-08"], sort=12, web=True,
              next_review=d(330))
    v = version(it, 1, "敷地内は全面禁煙です", """当院は、健康増進法の趣旨に基づき、建物内および敷地内を全面禁煙としています。

加熱式たばこ・電子たばこを含め、敷地内での喫煙はご遠慮ください。""", "current", d(-600), user="koho", layout="A3P")
    post_all(it, v, d(-598), user="koho")
    version(it, 2, "敷地内は全面禁煙です", v.body + "\n\n!! 駐車場の車内での喫煙もご遠慮ください。", "draft", d(14),
            user="koho", summary="駐車場での喫煙に関する苦情を受けて追記")

    # 写真（掲示写真のダミー）
    for p in Posting.select().where(Posting.removed_on.is_null()).limit(6):
        files.save_bytes(_png(), f"掲示写真_{p.location.code}.png", "posting", p.id, users["kango"])

    # 点検記録
    for lc, days, inspector in [("L-03", -30, "iji"), ("L-06", -30, "kango"), ("L-05", -100, "iji"), ("L-08", -100, "kango")]:
        loc = locs[lc]
        ins = Inspection.create(location=loc, inspected_on=d(days), inspector=users[inspector])
        ng = False
        for link in loc.item_links:
            cur = link.item.current_version
            p = services.current_posting(link.item, loc)
            res = "ok"
            if p is None:
                res = "missing"
            elif cur and p.version_id != cur.id and days > -20:
                res = "old"
            if lc == "L-08" and link.item.code == "K-012":
                res = "damaged"
            ng = ng or res != "ok"
            InspectionResult.create(inspection=ins, item=link.item, expected_version=cur, result=res,
                                    note="角がはがれかけている" if res == "damaged" else "")
        ins.overall = "ng" if ng else "ok"
        ins.save()
        files.save_bytes(_png((225, 235, 220)), f"点検写真_{lc}.png", "inspection", ins.id, users[inspector])

    # URL点検結果の例（デモでは実際の通信はしない）
    for t in WebTarget.select():
        wp = services.current_web_posting(t)
        cur = t.item.current_version
        if wp and cur and wp.version_id == cur.id:
            t.last_check_result, t.last_check_detail = "ok", f"現行版マーカー（{cur.marker}）を確認（デモ）"
        elif wp:
            t.last_check_result, t.last_check_detail = "old", "旧版のマーカーのみ検出（デモ）"
        else:
            t.last_check_result, t.last_check_detail = "missing", "掲載が見つかりません（デモ）"
        t.last_check_at = now() - dt.timedelta(days=2)
        t.save()

    AuditLog.create(action="demo_reset", target_type="system", summary="デモデータを投入しました")


def reset():
    wipe()
    seed()


def maybe_auto_reset():
    """デモモードで一定時間が経過していればリセット。各リクエストの前に呼ぶ。"""
    if not config.DEMO_MODE or config.DEMO_RESET_HOURS <= 0:
        return False
    if Setting.get_value("demo_data") != "1" and User.select().exists():
        # デモデータ以外（本番データ）が入ったDBは、デモモードでも自動で消去しない
        if not getattr(maybe_auto_reset, "_warned", False):
            import sys
            print("[MedNotice] デモモードですが、DBにデモ以外のデータがあるため自動リセットを行いません。"
                  f"（{config.DB_PATH}）", file=sys.stderr)
            maybe_auto_reset._warned = True
        return False
    last = Setting.get_value("demo_last_reset")
    try:
        last_dt = dt.datetime.fromisoformat(last) if last else None
    except ValueError:
        last_dt = None
    if last_dt and (dt.datetime.now() - last_dt).total_seconds() < config.DEMO_RESET_HOURS * 3600:
        return False
    reset()
    return True
