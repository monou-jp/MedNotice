# 導入ガイド

MedNotice を院内の PC・サーバに導入する手順です。まず試してみたい場合は、[README のクイックスタート](../README.md#クイックスタート5分で試す) でデモを起動してください。

- [必要なもの](#必要なもの)
- [Windows に導入する](#windows-に導入する)
- [Linux に導入する](#linux-に導入する)
- [閉域網（インターネットに出られない環境）への導入](#閉域網インターネットに出られない環境への導入)
- [HTTPS 化・リバースプロキシ配下で動かす](#https-化リバースプロキシ配下で動かす)
- [レンタルサーバ（CGI）で動かす](#レンタルサーバcgiで動かす)
- [掲示 PDF のフォント](#掲示-pdf-のフォント)
- [初期設定](#初期設定)
- [運用前チェックリスト](#運用前チェックリスト)
- [バージョンアップ](#バージョンアップ)
- [アンインストール](#アンインストール)
- [困ったとき](#困ったとき)

---

## 必要なもの

| 項目 | 内容 |
|---|---|
| OS | Windows 10/11・Windows Server、Linux、macOS のいずれか |
| Python | 3.10 以上 |
| 機器 | 院内 LAN に接続され、常時起動している PC またはサーバ（事務用 PC 1 台で可） |
| ブラウザ | Microsoft Edge / Google Chrome / Safari / Firefox の最新版（スマホ・タブレット可） |
| ディスク | 本体は数 MB。添付ファイル・写真・バックアップの量に応じて増えます（目安：数 GB の空き） |

DB サーバは不要です（SQLite を使います）。

---

## Windows に導入する

### 1. Python をインストール

[python.org](https://www.python.org/downloads/windows/) から Python 3.10 以上のインストーラを入手して実行します。
最初の画面で **「Add python.exe to PATH」にチェック** を入れてください。

### 2. MedNotice を配置

[リリース](https://github.com/monou-jp/MedNotice/releases) から ZIP をダウンロードして `C:\mednotice` などに展開します（git を使う場合は `git clone https://github.com/monou-jp/MedNotice.git C:\mednotice`）。

### 3. パッケージをインストールして起動

コマンドプロンプトで次を実行します。

```bat
cd C:\mednotice
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

`MedNotice を起動しました: http://localhost:8080/` と表示されれば起動しています。
ブラウザで `http://localhost:8080/` を開くと [初期設定画面](#初期設定) が表示されます。

### 4. 他の PC から接続できるようにする

1. このPCの IP アドレスを確認します（コマンドプロンプトで `ipconfig`）
2. **Windows Defender ファイアウォール** →「詳細設定」→「受信の規則」→「新しい規則」で、TCP 8080 の受信を許可します。
   「スコープ」でリモート IP アドレスを **院内 LAN のアドレス範囲だけ** に限定してください
3. 他の PC から `http://（IPアドレス）:8080/` を開きます

### 5. 常時起動させる

PC の起動時に自動で起動するよう、**タスク スケジューラ** に登録します。

1. 「タスクの作成」→「全般」で「ユーザーがログオンしているかどうかにかかわらず実行する」を選択
2. 「トリガー」→「新規」→「タスクの開始: スタートアップ時」
3. 「操作」→「新規」
   - プログラム: `C:\mednotice\.venv\Scripts\python.exe`
   - 引数: `run.py`
   - 開始: `C:\mednotice`
4. 「設定」で「タスクを停止するまでの時間」のチェックを外す

NSSM などでWindows サービスにしても構いません。

---

## Linux に導入する

```sh
sudo useradd --system --home /opt/mednotice --shell /usr/sbin/nologin mednotice
sudo git clone https://github.com/monou-jp/MedNotice.git /opt/mednotice
sudo chown -R mednotice: /opt/mednotice
cd /opt/mednotice
sudo -u mednotice python3 -m venv .venv
sudo -u mednotice .venv/bin/pip install -r requirements.txt
sudo -u mednotice .venv/bin/python run.py --host 127.0.0.1 --port 8080   # 動作確認（Ctrl+C で停止）
```

systemd で常駐させます（`/etc/systemd/system/mednotice.service`）。

```ini
[Unit]
Description=MedNotice
After=network.target

[Service]
User=mednotice
WorkingDirectory=/opt/mednotice
ExecStart=/opt/mednotice/.venv/bin/python run.py --port 8080
Restart=always
# Environment=MEDNOTICE_COOKIE_SECURE=1
# Environment=MEDNOTICE_TRUST_PROXY=1

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now mednotice
```

日本語フォントが無い場合は `sudo apt install fonts-ipaexfont-gothic`（Debian/Ubuntu）などで入れるか、[フォント](#掲示-pdf-のフォント) を参照してください。

---

## 閉域網（インターネットに出られない環境）への導入

インターネットに出られる PC でパッケージを取得し、院内へ持ち込みます。

```sh
# インターネットに出られるPCで（導入先と同じ OS・同じ Python のバージョンで実行）
pip download -r requirements.txt -d wheels

# wheels フォルダと MedNotice 一式を院内PCへコピーして
pip install --no-index --find-links=wheels -r requirements.txt
```

画面の CSS・JavaScript（Bootstrap）は `static/vendor/` に同梱しており、外部 CDN は使いません。
起動後に外部へ通信するのは、設定で「URL 点検」を有効にした場合だけです。

---

## HTTPS 化・リバースプロキシ配下で動かす

院内でも、可能であれば HTTPS 化を推奨します。IIS・nginx・Apache をリバースプロキシにして、MedNotice は `127.0.0.1` だけで待ち受けます。

nginx の例（`https://intra.example.local/mednotice/` で公開する場合）:

```nginx
location /mednotice/ {
    proxy_pass http://127.0.0.1:8080/mednotice/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 25m;
}
```

MedNotice 側の環境変数:

```sh
MEDNOTICE_HOST=127.0.0.1
MEDNOTICE_URL_PREFIX=/mednotice     # サブパスで公開する場合のみ
MEDNOTICE_COOKIE_SECURE=1           # HTTPS の場合
MEDNOTICE_TRUST_PROXY=1             # 操作ログにクライアントの IP を記録する
```

`MEDNOTICE_TRUST_PROXY=1` はリバースプロキシ経由でしか接続できない構成のときだけ設定してください（直接接続できると IP アドレスを偽装されます）。

IIS の場合は「URL 書き換え」と「Application Request Routing（ARR）」でリバース プロキシ規則を作成し、同様に設定します。

---

## レンタルサーバ（CGI）で動かす

Python 3.10 以上の CGI が使える Apache のサーバでは、同梱の `index.cgi` と `.htaccess` で動かせます。主に公開デモ用です。

1. 一式をアップロードし、`pip install --user -r requirements.txt`（または `pip install -t lib`）でパッケージを入れる
2. `index.cgi` に実行権限を付ける（`chmod 755 index.cgi`）。改行コードは LF にしてください
3. 必要に応じて `.htaccess` の `SetEnv` を有効にする
   - 公開デモにする場合のみ `SetEnv MEDNOTICE_DEMO 1`（一定時間ごとに全データがダミーに戻ります）
   - データは公開ディレクトリの外に置くのが安全です：`SetEnv MEDNOTICE_DATA_DIR /home/ユーザー名/mednotice-data`
4. **`https://（設置先）/data/mednotice.sqlite3` と `https://（設置先）/mednotice/config.py` が 403 または 404 になることを必ず確認** してください

CGI はリクエストごとに起動するため、院内での本番運用には `run.py`（waitress）を推奨します。

---

## 掲示 PDF のフォント

掲示 PDF には日本語フォントを **埋め込む** ことを推奨します。埋め込まないと、閲覧する PC によっては文字が表示されません（閉域網では Adobe Reader の日本語フォントパックを入手できない場合があります）。

MedNotice は次の順で TrueType フォントを自動で探して埋め込みます。現在のフォントは「管理 → 設定」で確認できます。

1. 環境変数 `MEDNOTICE_PDF_FONT` で指定したファイル
2. `fonts/ipaexg.ttf`（IPAex ゴシックを置いた場合）
3. Windows の BIZ UDゴシック／MS ゴシック／メイリオ／游ゴシック
4. Linux の IPA フォント・Takao フォント 等

Windows では通常そのまま埋め込まれます。Linux で見つからない場合は、[IPAex フォント](https://moji.or.jp/ipafont/) の `ipaexg.ttf` を `fonts/` に置いてください。
TrueType 形式（`.ttf` / `.ttc`）のみ使えます。OpenType（CFF）形式の `.otf` は使えません。

---

## 初期設定

初回アクセス時に **初期設定画面** が表示されます。**起動したらすぐに完了させてください**（管理者が未登録の間は、接続できる誰でも初期設定画面を操作できます）。

1. 病院名、ホームページの URL
2. 管理者アカウント（ログイン ID・氏名・パスワード）
3. 部署（1 行に 1 つ）
4. 掲示場所（`コード,名称,エリア` を 1 行に 1 つ）
5. 根拠マスタのサンプルを投入するか
6. URL 点検を有効にするか（外部に出られない環境ではオフ）

続けて、[使い方ガイドの「立ち上げの手順」](usage.md#立ち上げの手順) に沿って登録を進めます。

---

## 運用前チェックリスト

- [ ] 初期設定を完了し、管理者のパスワードを安全に保管した
- [ ] ファイアウォールで、待受ポートへの接続元を院内 LAN に限定した（インターネットから接続できない）
- [ ] （可能なら）HTTPS 化し、`MEDNOTICE_COOKIE_SECURE=1` を設定した
- [ ] リバースプロキシ配下の場合だけ `MEDNOTICE_TRUST_PROXY=1` を設定した
- [ ] 利用者ごとにアカウントを作成し、必要最小限の権限を付けた（共有アカウントを使わない）
- [ ] 自動バックアップ（`python manage.py backup --keep 30`）をタスクスケジューラ／cron に登録し、`data/backups/` を別ディスク・NAS にもコピーする運用にした
- [ ] バックアップから復元できることを、一度テスト環境で確認した
- [ ] 掲示 PDF に日本語フォントが埋め込まれている（管理 → 設定 で「埋め込み」と表示される）
- [ ] 根拠マスタのサンプルを自院の届出状況・最新の告示・通知で確認し、確認したものから「サンプル」を外した
- [ ] CGI の場合、`data/` 以下やソースファイルが Web から読めないことを確認した
- [ ] ソースコードを改変した場合、`MEDNOTICE_SOURCE_URL` を改変後のソースの入手先にした（AGPL 第3版第13条。[COMMERCIAL_LICENSE.md](../COMMERCIAL_LICENSE.md) 参照）

---

## バージョンアップ

1. **バックアップを取る**（管理 → バックアップ・復元 →「今すぐダウンロード」、または `python manage.py backup`）
2. MedNotice を停止する
3. 新しい版のファイルで上書きする（`data/` はそのまま残す。git の場合は `git pull`）
4. `pip install -r requirements.txt` を実行する
5. 起動する

テーブルに列が追加された場合は、起動時に既存の DB へ自動で追加されます。[CHANGELOG.md](../CHANGELOG.md) で変更点を確認してください。

---

## アンインストール

MedNotice を停止し、タスクスケジューラ／systemd の登録を削除してから、フォルダを削除します。
`data/`（DB・添付・バックアップ）には記録が残っているので、必要に応じて保管してから削除してください。

---

## 困ったとき

| 症状 | 対処 |
|---|---|
| 他の PC から開けない | ファイアウォールの許可、`MEDNOTICE_HOST` が `0.0.0.0` になっているか、IP アドレスを確認 |
| 管理者のパスワードを忘れた・ロックされた | サーバ上で `python manage.py set-password 管理者のID` を実行 |
| 掲示 PDF の文字が表示されない | [フォント](#掲示-pdf-のフォント) を確認。管理 → 設定 に現在のフォントが表示されます |
| 「CSRF トークンが不正です」と表示される | 画面を再読み込みしてやり直してください。長時間開いたままの画面や、ログインし直した後に起きます |
| ポート 8080 が使われている | `python run.py --port 8000` のように別のポートを指定 |
| `database is locked` と表示される | 同じ `data/` を複数の MedNotice で同時に開いていないか確認。ネットワークドライブ上に `data/` を置かないでください |
