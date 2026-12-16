# 設定リファレンス

MedNotice の設定は 2 種類あります。

- **起動設定（環境変数）** — 起動前に決まっている必要がある値（ポート・保存先・HTTPS など）
- **運用設定（画面）** — 病院ごとの運用差（病院名・警告日数・URL 点検・メールなど）。「管理 → 設定」で変更し、DB に保存されます

---

## 起動設定（環境変数）

| 変数 | 既定値 | 内容 |
|---|---|---|
| `MEDNOTICE_HOST` | `0.0.0.0` | 待受アドレス（`run.py --host` でも可）。リバースプロキシ配下では `127.0.0.1` |
| `MEDNOTICE_PORT` | `8080` | 待受ポート（`run.py --port` でも可） |
| `MEDNOTICE_DATA_DIR` | `./data`（デモ時は `./data-demo`） | DB・添付・バックアップの保存先 |
| `MEDNOTICE_DB` | `（DATA_DIR）/mednotice.sqlite3` | DB ファイルのパス |
| `MEDNOTICE_UPLOAD_DIR` | `（DATA_DIR）/uploads` | 添付・写真の保存先 |
| `MEDNOTICE_BACKUP_DIR` | `（DATA_DIR）/backups` | バックアップ ZIP の保存先 |
| `MEDNOTICE_EXPORT_DIR` | `（DATA_DIR）/exports` | 書き出しファイルの一時保存先 |
| `MEDNOTICE_URL_PREFIX` | （なし） | サブパスで公開する場合（例 `/mednotice`） |
| `MEDNOTICE_COOKIE_SECURE` | `0` | HTTPS 運用時は `1`（Cookie に Secure 属性、HSTS ヘッダー） |
| `MEDNOTICE_TRUST_PROXY` | `0` | リバースプロキシ配下のときだけ `1`。`X-Forwarded-For` を操作ログの IP に使う |
| `MEDNOTICE_SESSION_HOURS` | `10` | ログインの有効時間（時間） |
| `MEDNOTICE_MAX_UPLOAD_MB` | `20` | 添付 1 ファイルの上限（MB） |
| `MEDNOTICE_PDF_FONT` | （自動） | 掲示 PDF に埋め込む日本語 TrueType フォントのパス |
| `MEDNOTICE_SOURCE_URL` | `https://github.com/monou-jp/MedNotice` | 画面フッターの「ソースコード」のリンク先。**ソースを改変して運用する場合は、改変後のソースの入手先に変更してください**（AGPL 第3版第13条） |
| `MEDNOTICE_DEMO` | `0` | `1` でデモモード（`run.py --demo` でも可） |
| `MEDNOTICE_DEMO_RESET_HOURS` | `6` | デモデータの自動リセット間隔（時間）。`0` で自動リセットしない |

ログイン失敗のロックは「5 回連続失敗で 15 分」です（`mednotice/config.py` の `LOGIN_MAX_FAILS` / `LOGIN_LOCK_MINUTES`）。

### 設定のしかた

Windows（コマンドプロンプト）:

```bat
set MEDNOTICE_PORT=8000
python run.py
```

タスクスケジューラから起動する場合は、`start-mednotice.bat` のようなバッチファイルに `set` と `python run.py` を書き、それを登録すると簡単です。

Linux（systemd）: ユニットファイルの `[Service]` に `Environment=MEDNOTICE_PORT=8000` と書きます。

CGI: `.htaccess` に `SetEnv MEDNOTICE_DATA_DIR /home/user/mednotice-data` のように書きます。

---

## 運用設定（管理 → 設定）

| 設定 | 既定 | 内容 |
|---|---|---|
| 病院名・略称 | — | 掲示 PDF・ホームページ書き出しに表示 |
| ホームページの URL | — | 参考情報 |
| 定期見直し周期の初期値（月） | 12 | 新しい掲示事項の見直し周期 |
| 見直し期限の事前警告（日前） | 30 | 何日前から「注意」にするか |
| 掲示期限の事前警告（日前） | 14 | 料金・担当医表など掲示期限のある版 |
| 掲示場所の点検周期の初期値（日） | 90 | 場所ごとに変更可 |
| 差し替え完了時に掲示写真を必須にする | オフ | 写真記録を徹底したい病院向け |
| 自分が作成・申請した版を承認できないようにする | オフ | 作成者と承認者を分ける（職務分掌）。承認者が 2 人以上いる場合に |
| 掲載先 URL の点検を有効にする | オフ | オフの間は外部に一切アクセスしません |
| URL 点検に使うプロキシ・タイムアウト | — / 10 秒 | 例 `http://proxy.hospital.local:8080` |
| 院内 SMTP サーバ・ポート・送信元・宛先 | — | リマインドメールを送る場合のみ。認証なし SMTP（院内リレー）に対応 |
| API トークン | 無効 | 発行すると [API](integration.md#他システムとの連携api) が有効になります |

設定の変更は操作ログに記録されます。
