# サードパーティ製ソフトウェア

MedNotice は次のソフトウェアを利用しています。各ソフトウェアの著作権はそれぞれの著作者に帰属し、各ライセンスに従います。

## 同梱しているもの（`static/vendor/`）

| ソフトウェア | バージョン | ライセンス | ライセンス全文 |
|---|---|---|---|
| [Bootstrap](https://getbootstrap.com/) | 5.3.8 | MIT | `static/vendor/bootstrap/LICENSE` |

## インストール時に取得するもの（`requirements.txt`）

| ソフトウェア | ライセンス |
|---|---|
| [Bottle](https://bottlepy.org/) | MIT |
| [Peewee](https://github.com/coleifer/peewee) | MIT |
| [Jinja2](https://jinja.palletsprojects.com/) | BSD-3-Clause |
| [MarkupSafe](https://markupsafe.palletsprojects.com/)（Jinja2 の依存） | BSD-3-Clause |
| [ReportLab](https://www.reportlab.com/opensource/) | BSD-3-Clause |
| [Pillow](https://python-pillow.org/)（ReportLab の依存） | MIT-CMU（HPND） |
| [waitress](https://docs.pylonsproject.org/projects/waitress/) | ZPL-2.1 |

## 同梱していないもの

- 掲示 PDF 用の日本語フォントは同梱していません。`fonts/` に置くか OS のフォントを使います（[fonts/README.txt](fonts/README.txt)）。IPAex フォントを置く場合は [IPA フォントライセンス v1.0](https://moji.or.jp/ipafont/license/) に従ってください。

## 外部サービス

MedNotice は外部サービスを利用しません。設定で「URL 点検」を有効にした場合のみ、登録した掲載先 URL へ HTTP(S) の GET リクエストを送ります。
