# 🩺 dev-manager

ローカルLLM（Ollama）で **Python / Kotlin** プロジェクトを解析し、開発マネージャー視点のMarkdownレポートを生成するCLIツール。

**クラウドAPI不要・無料・無制限。** コードは外部に送信されません。

## 何をするか

プロジェクトフォルダを指定すると、1本のレポート（Markdown）を生成します：

- 📋 **プロジェクト概要** — 目的・主要コンポーネントの要約
- 🚧 **未完成の検出** — TODO/FIXMEコメント、`pass`/`NotImplementedError` だけのスタブ関数
- 🧪 **テスト不足の検出** — テストから参照されていない公開関数・クラス
- 💡 **バグ候補・品質所見・次機能の提案** — LLMによる「候補」（断定しない設計）
- 📁 **ファイル別サマリー** — 行数・関数数・docstring

## 設計のポイント

**「コードを読むのは機械、判断するのはLLM」** の役割分担で、小型ローカルLLMでも実用になるよう設計しています。

```
scan → ast解析 → 機械検出（決定的） → LLM呼び出しは3回だけ → Markdownレポート
```

1. `ast` モジュールで全ファイルを構造解析し、コンパクトなダイジェストに圧縮
2. TODO・スタブ・テスト対応は正規表現とASTで**決定的に**検出（LLMに数えさせない）
3. LLMは「概要」「優先度付け」「提案」の3回だけ呼ぶ（RTX 3070実測: 小規模プロジェクトで約10〜15分）
4. Ollamaの `format` にJSON Schemaを渡し、構造化出力を強制（パース失敗ゼロ）

## 必要環境

- Python 3.10+（外部ライブラリ不要・標準ライブラリのみ）
- [Ollama](https://ollama.com/)（`http://127.0.0.1:11434`）
- モデル: `qwen3.6:35b-a3b`（既定）/ `gemma4:12b`（自動フォールバック）

## 使い方

```powershell
python main.py <プロジェクトパス>

# 例
python main.py C:\path\to\my-project

# オプション
python main.py <path> --model gemma4:12b   # モデル指定
python main.py <path> --out report.md      # 出力先指定
python main.py <path> --skip-llm           # 機械解析のみ（数秒で完了）
python main.py <path> --max-files 50       # 解析ファイル数上限
python main.py <path> --deep 3             # 行数上位3ファイルを全文LLM解析（+約2〜5分/ファイル）
python main.py <path> --issues             # GitHub Issueドラフトを生成（登録はしない）
python main.py <path> --obsidian           # レポートをObsidian Vaultにも保存
python main.py <path> --hybrid             # 提案・deep解析だけClaude APIで高精度に（下記）
```

### ハイブリッドモード（--hybrid）

高度な判断が要るフェーズ（バグ候補・提案・`--deep` 全文解析）だけを Claude API（`claude-opus-4-8`・structured outputs）に投げ、機械的な解析と概要・優先度付けはローカルLLMのまま実行します。

- 要 `pip install anthropic` と `ANTHROPIC_API_KEY` 環境変数
- API呼び出しに失敗した場合（キー未設定・レート制限・接続エラー等）は**自動でローカルLLMにフォールバック**するので、付けても壊れません

レポートは `reports/<プロジェクト名>_<日時>.md` に保存されます。対象プロジェクトには一切書き込みません（読み取り専用）。

### コミットメッセージ提案

```powershell
python commitmsg.py <リポジトリパス>
```

staged（なければ unstaged）の diff を読み、Conventional Commits 形式のメッセージを提案します。コミット自体は行いません。

### レポートビューア（Streamlit）

```powershell
streamlit run viewer.py   # 要: pip install streamlit
```

プロジェクト別にレポートを閲覧でき、前回実行との差分（TODO・テスト未対応数など）と推移チャートを表示します。履歴は各レポートと一緒に保存される統計JSON（サイドカー）から読み込みます。

## 構成

| ファイル | 役割 |
|---|---|
| `main.py` | CLIエントリ・パイプライン統括 |
| `scanner.py` | ファイル走査・言語判定（venv/build/.gradle等を除外） |
| `digest.py` | Python AST構造解析（関数・クラス・docstring・スタブ） |
| `kotlin_digest.py` | Kotlin構造解析（正規表現ベース・`TODO()`スタブ検出） |
| `detect.py` | 機械検出（TODO・スタブ・テスト対応表） |
| `llm_client.py` | Ollama呼び出し（JSON Schema・フォールバック付き） |
| `schemas.py` | 構造化出力のJSON Schema定義 |
| `report.py` | Markdownレポート・Issueドラフト・統計JSON組み立て |
| `commitmsg.py` | git diff からコミットメッセージ提案 |
| `viewer.py` | Streamlitレポートビューア（履歴比較） |

## 対応言語

- **Python**: `ast` による厳密な構造解析
- **Kotlin/Android**: 正規表現ベースの近似解析（`fun`/`class`/`object`/`interface`、`private` 除外、`TODO()` スタブ検出、`test`/`androidTest` 対応付け）

言語はファイル数の多い方が自動選択されます。

## ロードマップ

- ~~Kotlin/Android対応~~ ✅ v2
- ~~`--deep` 全文読み込み解析~~ ✅ v3
- ~~GitHub Issueドラフト / コミットメッセージ生成~~ ✅ v3
- ~~Streamlitビューア・履歴比較~~ ✅ v3
- ~~Obsidian Vault への出力オプション~~ ✅ v4（`--obsidian`）
- ~~Claude API ハイブリッド（高精度モード）~~ ✅ v4（`--hybrid`）
