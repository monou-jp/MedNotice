# コントリビューションガイド

MedNotice への協力に関心をお持ちいただきありがとうございます。不具合報告・改善提案・ドキュメントの修正・プルリクエストを歓迎します。

## はじめに必ずお読みください：ライセンスと CLA

本プロジェクトは **AGPL-3.0-or-later** と **商用ライセンス** のデュアルライセンスで提供しています（[COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md)）。
いただいたコードを両方のライセンスで提供できるよう、プルリクエストを取り込む前に **[コントリビューターライセンス契約（CLA）](CLA.md)** への同意をお願いしています。

- 初めてプルリクエストを作成すると、CLA Assistant（GitHub Actions）が案内コメントを投稿します
- CLA を読み、同意いただける場合は、案内に従って次の文をコメントしてください

  ```
  I have read the CLA Document and I hereby sign the CLA
  ```

- 同意は GitHub アカウント単位で記録され、2 回目以降は不要です
- 勤務先の業務として貢献する場合は、勤務先の許可を得たうえで、事前にご連絡ください
- CLA に同意いただけない場合、そのプルリクエストは取り込めません（Issue での提案は歓迎します）

## Issue

- 不具合は「不具合の報告」テンプレートで、再現手順・バージョン・動作方式（run.py / CGI / リバースプロキシ配下 など）を添えてください
- **職員名・患者情報などの個人情報、パスワード、APIトークン、DB ファイル、バックアップZIPは添付しないでください**
- 脆弱性は公開の Issue ではなく [SECURITY.md](SECURITY.md) の方法で報告してください
- 診療報酬・施設基準の解釈に関するご質問にはお答えできません（根拠マスタは各医療機関で確認して登録する前提です）

## 開発環境

```bash
git clone https://github.com/monou-jp/MedNotice.git
cd MedNotice
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python run.py --demo                 # http://127.0.0.1:8080 （data-demo/ にデモデータ）
python -m pytest -q                  # テスト
```

テストは一時ディレクトリの DB を使い、手元の `data/` や `data-demo/` には影響しません。

## 方針

- **閉域網で動くこと**: 院内 LAN（インターネット接続なし）で使われるため、外部 CDN・外部 API・外部フォントは使いません。CSS / JS は `static/vendor/` に同梱します。追加する場合は MIT など AGPL・商用ライセンスの両方と両立するライセンスのものに限り、`LICENSE` ファイルを同梱し [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) に追記してください
- **依存ライブラリを増やさない**: 事務用 PC 1 台・レンタルサーバの CGI でも動くよう、`requirements.txt` の追加は慎重に判断します
- **Python 3.10 以上** で動くコードにしてください
- **画面の文言は日本語**。医療機関の現場の言葉に合わせます
- **制度の内容をコードに埋め込まない**: 診療報酬・施設基準・法令の要件は根拠マスタ（データ）で扱い、コードに条文や点数を書かないでください
- **権限の確認**: 新しい画面・API には `@require("viewer" | "poster" | "editor" | "approver" | "admin")` を付けてください。POST は CSRF トークンが自動で検証されます（フォームには `{{ csrf_field() }}` を入れてください）
- **テンプレート**: Jinja2 の自動エスケープを前提にし、`|safe` は `markup.to_html()` の出力以外に使わないでください。外部 URL をリンクにする場合は `|safe_url` を通してください
- **インラインスクリプト禁止**: CSP で `script-src 'self'` にしているため、`<script>…</script>` や `onclick=` は使えません。`static/app.js` に処理を書き、`data-*` 属性で指定してください
- **DB の変更**: 列の追加は `models.py` に `null=True` または `default=` 付きで定義すれば、起動時に既存 DB へ自動で追加されます。列の削除・型変更・データ変換が必要な場合は、Issue で相談してください
- 新しいソースファイルの先頭には次のヘッダーを付けてください

  ```python
  # SPDX-License-Identifier: AGPL-3.0-or-later
  # Copyright (C) 2026 門王 (monou.jp)
  ```

## プルリクエスト

1. `main` から作業ブランチを作成します
2. 変更に対応するテストを `tests/` に追加し、`python -m pytest -q` がすべて成功することを確認します
3. 利用者に影響する変更は [CHANGELOG.md](CHANGELOG.md) の「未リリース」に追記します
4. プルリクエストのテンプレートのチェック項目（CLA への同意を含む）を確認して送信します

大きな変更（新機能・画面構成の変更など）は、着手前に Issue で相談いただけると、方向性のすれ違いを防げます。
