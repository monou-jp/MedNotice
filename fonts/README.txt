掲示PDFに埋め込む日本語フォントを置く場所です（任意）。

IPAexゴシック（ipaexg.ttf）をこのフォルダに置くと、自動で使用されます。
  入手先: https://moji.or.jp/ipafont/
  ライセンス: IPAフォントライセンスv1.0（再配布可）

Windows では BIZ UDゴシック / MS ゴシック等が自動で使われるため、通常は不要です。
別のフォントを使う場合は環境変数 MEDNOTICE_PDF_FONT にパスを指定してください。
（TrueType形式 .ttf / .ttc のみ。OpenType(CFF)形式の .otf は使えません）
