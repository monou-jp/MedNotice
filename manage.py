# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 門王 (monou.jp)
"""運用コマンド。タスクスケジューラ／cron から呼び出す想定。

    python manage.py init                    # DB作成（初回はブラウザのセットアップ画面でも可）
    python manage.py create-admin ID 氏名     # 管理者を追加（パスワードは対話入力）
    python manage.py set-password ID         # パスワード再設定・ロック解除（管理者を忘れた場合など）
    python manage.py --demo demo-reset       # デモデータ（data-demo/）を初期状態に戻す
    python manage.py backup [--keep 30]      # data/backups にバックアップZIPを作成（古いものは削除）
    python manage.py restore FILE.zip        # バックアップから復元（復元前の状態は自動保存）
    python manage.py remind [--mail]         # 要対応事項を表示（--mail で院内SMTPに送信）
    python manage.py promote                 # 適用日が来た承認済み版を現行版に切替
    python manage.py check-urls              # 掲載先URLを点検（設定で有効な場合のみ）
    python manage.py export-web DIR          # ホームページ用HTMLをフォルダに書き出し
    python manage.py purge-logs --days 1825  # 古い閲覧ログを削除（操作ログは残す）
"""
import argparse
import datetime as dt
import getpass
import io
import os
import sys
import zipfile
from pathlib import Path


def main():
    from mednotice import __version__
    p = argparse.ArgumentParser(description="MedNotice 運用コマンド")
    p.add_argument("--version", action="version", version=f"MedNotice {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    ca = sub.add_parser("create-admin"); ca.add_argument("username"); ca.add_argument("name")
    sp = sub.add_parser("set-password"); sp.add_argument("username")
    dr = sub.add_parser("demo-reset"); dr.add_argument("--yes", action="store_true", help="確認を省略")
    b = sub.add_parser("backup"); b.add_argument("--keep", type=int, default=30)
    r = sub.add_parser("restore"); r.add_argument("file")
    rm = sub.add_parser("remind"); rm.add_argument("--mail", action="store_true")
    sub.add_parser("promote")
    sub.add_parser("check-urls")
    ew = sub.add_parser("export-web"); ew.add_argument("dir"); ew.add_argument("--all", action="store_true")
    pl = sub.add_parser("purge-logs"); pl.add_argument("--days", type=int, default=1825)
    p.add_argument("--demo", action="store_true",
                   help="デモモードのデータ（data-demo/）を対象にする（run.py --demo と同じ）")
    a = p.parse_args()
    if a.demo:
        os.environ["MEDNOTICE_DEMO"] = "1"

    from mednotice.models import init_db, User, AuditLog
    init_db()

    if a.cmd == "init":
        print("データベースを初期化しました。ブラウザで開くと初期設定画面が表示されます。")
    elif a.cmd == "create-admin":
        from mednotice.auth import hash_password, password_problem
        if User.get_or_none(User.username == a.username):
            sys.exit(f"ログインID {a.username} は既にあります。パスワードを忘れた場合は set-password を使ってください。")
        pw = getpass.getpass("パスワード: ")
        prob = password_problem(pw)
        if prob:
            sys.exit(prob)
        if pw != getpass.getpass("パスワード（確認）: "):
            sys.exit("パスワードが一致しません")
        User.create(username=a.username, display_name=a.name, role="admin", password_hash=hash_password(pw))
        AuditLog.create(action="create", target_type="user", summary=f"CLIで管理者を作成: {a.username}")
        print("作成しました。")
    elif a.cmd == "set-password":
        from mednotice.auth import hash_password, password_problem
        from mednotice.models import Session
        u = User.get_or_none(User.username == a.username)
        if not u:
            sys.exit(f"ログインID {a.username} は見つかりません。")
        pw = getpass.getpass("新しいパスワード: ")
        prob = password_problem(pw)
        if prob:
            sys.exit(prob)
        if pw != getpass.getpass("新しいパスワード（確認）: "):
            sys.exit("パスワードが一致しません")
        u.password_hash = hash_password(pw)
        u.failed_count, u.locked_until, u.active = 0, None, True
        u.must_change_password = False
        u.save()
        Session.delete().where(Session.user == u).execute()
        AuditLog.create(action="password_reset", target_type="user", target_id=str(u.id),
                        summary=f"CLIでパスワード再設定・ロック解除: {u.username}")
        print("再設定しました（ロックも解除しました）。")
    elif a.cmd == "demo-reset":
        from mednotice import demo
        if User.select().exists() and not a.yes:
            if input("現在のデータをすべて消去してデモデータに置き換えます。よろしければ yes と入力: ").strip() != "yes":
                sys.exit("中止しました")
        demo.reset()
        print("デモデータを投入しました（パスワード: demo-pass-2026）。")
    elif a.cmd == "backup":
        from mednotice.backup import create_backup_file
        print(create_backup_file(keep=a.keep))
    elif a.cmd == "restore":
        from mednotice.backup import restore_backup_bytes
        if input("現在のデータを置き換えます。よろしければ yes と入力: ").strip() != "yes":
            sys.exit("中止しました")
        m, safety = restore_backup_bytes(Path(a.file).read_bytes())
        print(f"復元しました（{m.get('created_at')} 作成）。復元前の状態: {safety}")
    elif a.cmd == "remind":
        from mednotice import services
        print(services.reminder_text())
        if a.mail:
            print(services.send_reminder_mail()[1])
    elif a.cmd == "promote":
        from mednotice import services
        print(f"{services.promote_due_versions()} 件を現行版に切り替えました。")
    elif a.cmd == "check-urls":
        from mednotice import urlcheck
        try:
            res = urlcheck.check_all()
        except urlcheck.CheckDisabled as e:
            sys.exit(str(e))
        AuditLog.create(action="url_check", target_type="system", summary=f"CLI URL一括点検 {len(res)}件")
        for k, v in res.items():
            print(k, v)
    elif a.cmd == "export-web":
        from mednotice import webexport
        data, n = webexport.build_zip(require_web=not a.all)
        out = Path(a.dir)
        out.mkdir(parents=True, exist_ok=True)
        zipfile.ZipFile(io.BytesIO(data)).extractall(out)
        print(f"{n} 件を {out} に書き出しました。")
    elif a.cmd == "purge-logs":
        cutoff = dt.datetime.now() - dt.timedelta(days=a.days)
        n = AuditLog.delete().where((AuditLog.action == "view") & (AuditLog.ts < cutoff)).execute()
        AuditLog.create(action="purge", target_type="system", summary=f"{a.days}日より前の閲覧ログ {n} 件を削除")
        print(f"{n} 件削除しました。")


if __name__ == "__main__":
    main()
