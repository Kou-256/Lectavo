<h1 align="center"><img src="assets/readme/hero.webp" alt="Lectavo — 講義動画と英語論文を、読める資料に。" width="100%" /></h1>

<p align="center">
  <a href="https://github.com/Kou-256/Lectavo/releases/latest"><img src="https://img.shields.io/badge/Windows%E7%89%88%E3%82%92%E3%83%80%E3%82%A6%E3%83%B3%E3%83%AD%E3%83%BC%E3%83%89-12a594?style=for-the-badge" alt="Windows版をダウンロード" /></a>
  <a href="https://lectavo.vercel.app"><img src="https://img.shields.io/badge/%E5%85%AC%E5%BC%8F%E3%82%B5%E3%82%A4%E3%83%88-0c1c17?style=for-the-badge" alt="公式サイト" /></a>
</p>
<p align="center">日本語 ・ <a href="README.en.md">English</a> ・ <a href="docs/guide.md">詳しい説明</a></p>

講義動画からスライドPDF・文字起こし・講義ノートを作り、英語のPDFを図や数式を残したまま日本語に翻訳し、MarkdownのノートをPDFにする、無料のWindowsアプリです。アカウントもPythonもAPIキーも要りません。

<img src="assets/readme/flow.webp" alt="講義動画を入れると、場面の変化を検出し、スライドPDF・文字起こし・講義ノートになる" width="100%" />

## 講義動画を資料にする

![抽出したスライドの確認・修正画面](docs/images/lectavo-review.png)

- スライドが変わった場面だけを抜き出し、重複を除いてPDFにします
- 話した内容を、時刻つきの文字起こし（TXT・SRT）にします
- スライドと説明を並べた、Markdownの講義ノートを作ります
- 不要なページの削除、並べ替え、取り逃した場面の追加もできます

| 抜き出す範囲を指定 | 音声だけでも文字起こし |
| --- | --- |
| ![スライド範囲の指定画面](docs/images/lectavo-region.png) | ![音声ファイルの処理画面](docs/images/lectavo-audio.png) |

## 英語のPDFを翻訳する

PDFの文字だけを訳して、元のページに書き戻します。レイアウトを崩さないための4つの手順です。

<p align="center"><img src="assets/readme/pdf-translate.svg" alt="PDF翻訳の4つの手順（読み取る・守る・訳す・書き戻す）を示すアニメーション" width="860" /></p>

1. **読み取る** — 文字のかたまりを見つけ、図・数式・参考文献は訳さない場所として分けます。
2. **守る** — Eu<sub>2</sub>O<sub>3</sub>のような化学式、μ(x)のような記号、引用番号に目印を付け、翻訳で崩れないようにします。
3. **訳す** — 段落ごとに翻訳します。標準はPCの中で動くLLM（Gemma 4 / Qwen3）で、Claude・OpenAI・Gemini・DeepLにも切り替えられます。
4. **書き戻す** — 訳文を元の枠に収め、下付き・上付き文字も小さくずらして描きます。翻訳PDFと対訳PDFを保存します。

| 原文と訳文を並べて比較 | 翻訳後のPDFを編集 |
| --- | --- |
| ![比較画面で訳文を選択](docs/images/translate-select.png) | ![翻訳後のPDFの編集画面](docs/images/translate-edit.png) |

17言語に対応し、訳し方は意訳・直訳・やさしい日本語から選べます。スキャンしたPDFもOCRで読み取ります。

<sub>画面の論文は、説明用に作った見本の文章です。</sub>

## MarkdownをPDFにする

![Markdown→PDFの画面。ファイルの一覧と用紙・文字の大きさの設定、右にPDFのプレビュー](docs/images/markdown-pdf.png)

- Markdownファイル（.md）をドロップするだけで、PDFにします。複数のファイルをまとめて変換できます
- 用紙（A4・B5・A5・Letter）、文字の大きさ、ページ番号を選べます。設定を変えるとプレビューがすぐに変わります
- 見出し・リスト・チェックリスト・表・コード・引用・PC内の画像に対応します。本文は文字のまま残るので、検索やコピーができます
- 元のファイルと同じフォルダに保存し、同じ名前のPDFは上書きしません。できたPDFは、そのままPDF翻訳にも回せます

## はじめかた

1. [最新のRelease](https://github.com/Kou-256/Lectavo/releases/latest)から `Lectavo-setup-*-x64.exe` をダウンロードして実行します。
2. 動画・音声・PDF・Markdownを画面にドラッグ＆ドロップします。
3. 出力内容と保存先を選び、「処理を開始」を押します。

| 項目 | 内容 |
| --- | --- |
| 対応OS | Windows 10 / 11（x64） |
| 動画 | MP4・MOV・MKV・AVI・WEBM・M4V |
| 音声 | MP3・M4A・WAV |
| GPU | 任意（CPUだけでも動きます） |

> [!NOTE]
> 配布ファイルは自己署名のため、Windowsの警告が表示される場合があります。Releaseに掲載したSHA-256で確認できます。

## プライバシー

動画・音声の処理と標準のPDF翻訳は、すべてPCの中で行います。PDF翻訳でClaude・OpenAI・Gemini・DeepLを選んだ場合だけ、選んだページの本文をそのサービスに送ります。文字起こしや翻訳のモデルは、初回にダウンロードします。

## もっと詳しく

- [使い方・設定・出力ファイル・既知の制限](docs/guide.md)
- [更新履歴](docs/guide.md#更新履歴)
- [開発環境とビルド](docs/guide.md#開発環境) ・ [コントリビューション](CONTRIBUTING.md) ・ [脆弱性の報告](SECURITY.md)

## ライセンス

[MIT License](LICENSE)。依存ライブラリには個別のライセンスが適用されます（[THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)）。
