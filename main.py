"""dev-manager: local-LLM powered project analysis reporter.

Usage:
    python main.py <project_path> [--model MODEL] [--out FILE] [--skip-llm] [--max-files N]

Pipeline:
    scan -> ast digest -> mechanical detectors -> 3 LLM calls (Ollama) -> Markdown report
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import llm_client
from detect import Findings, run_detectors
from digest import FileDigest, digest_project
from report import build_report, save_report
from scanner import ProjectFiles, scan
from schemas import OVERVIEW_SCHEMA, PRIORITY_SCHEMA, SUGGESTION_SCHEMA

TOOL_DIR = Path(__file__).resolve().parent
MAX_DIGEST_CHARS = 16000  # keep the prompt within the model context (num_ctx=8192)

SYSTEM_PROMPT = (
    "あなたは経験豊富なソフトウェア開発マネージャーです。"
    "Pythonプロジェクトの機械解析ダイジェストを読み、日本語で簡潔かつ具体的に答えてください。"
    "推測で断定せず、根拠が薄いものは控えめな表現にしてください。"
)


def build_digest_text(files: ProjectFiles, digests: list[FileDigest], findings: Findings) -> str:
    """Compact, LLM-friendly plain-text digest of the whole project."""
    lines: list[str] = [f"PROJECT: {files.root.name}", ""]
    for d in digests:
        doc = f' doc:"{d.module_doc}"' if d.module_doc else ""
        err = f" PARSE_ERROR:{d.parse_error}" if d.parse_error else ""
        lines.append(f"FILE {d.rel_path} ({d.total_lines} lines){doc}{err}")
        if d.imports:
            lines.append(f"  imports: {', '.join(sorted(set(d.imports))[:15])}")
        for fn in d.functions:
            stub = " [STUB]" if fn.is_stub else ""
            lines.append(f"  def {fn.name}({', '.join(fn.args)}) L{fn.lineno} ({fn.body_lines}行){stub}")
        for cls in d.classes:
            lines.append(f"  class {cls.name} L{cls.lineno}")
            for m in cls.methods:
                stub = " [STUB]" if m.is_stub else ""
                lines.append(f"    def {m.name}({', '.join(m.args)}) L{m.lineno}{stub}")
    lines.append("")
    if findings.todos:
        lines.append("TODO_COMMENTS:")
        lines += [f"  {t.rel_path}:{t.lineno} {t.tag}: {t.text}" for t in findings.todos]
    if findings.stubs:
        lines.append("STUB_FUNCTIONS:")
        lines += [f"  {s.rel_path}:{s.lineno} {s.qualname}" for s in findings.stubs]
    if findings.untested:
        lines.append("UNTESTED_PUBLIC_UNITS:")
        lines += [f"  {g.rel_path}:{g.lineno} {g.qualname}" for g in findings.untested]
    if not findings.has_tests:
        lines.append("NOTE: このプロジェクトにはテストファイルが存在しない")

    text = "\n".join(lines)
    if len(text) > MAX_DIGEST_CHARS:
        text = text[:MAX_DIGEST_CHARS] + "\n...(以下省略)"
    return text


def run_llm_phase(digest_text: str, findings: Findings, model: str, log=print):
    """Three structured LLM calls: overview, prioritisation, suggestions."""
    models_used: list[str] = []
    overview = priorities = suggestions = None

    log("  [1/3] プロジェクト概要を生成中...")
    try:
        overview, used = llm_client.chat_json(
            SYSTEM_PROMPT,
            f"次のプロジェクトダイジェストを読んで、概要を答えてください。\n\n{digest_text}",
            OVERVIEW_SCHEMA, model=model, log=log,
        )
        models_used.append(used)
    except llm_client.LlmError as e:
        log(f"  概要生成に失敗: {e}")

    has_findings = findings.todos or findings.stubs or findings.untested
    if has_findings:
        log("  [2/3] 未完成項目の優先度付け中...")
        try:
            priorities, used = llm_client.chat_json(
                SYSTEM_PROMPT,
                "ダイジェスト内の TODO_COMMENTS / STUB_FUNCTIONS / UNTESTED_PUBLIC_UNITS から"
                "重要なものを最大10件選び、優先度(high/medium/low)を付けてください。"
                "titleには「関数名＋やるべきこと」を表す短い日本語を書いてください"
                "（例:「generateのエラー処理をテストする」）。titleにhigh/medium/low等の優先度を書いてはいけません。"
                f"locationには「ファイルパス:行番号」を入れてください。\n\n{digest_text}",
                PRIORITY_SCHEMA, model=model, log=log,
            )
            models_used.append(used)
        except llm_client.LlmError as e:
            log(f"  優先度付けに失敗: {e}")
    else:
        log("  [2/3] 機械検出ゼロのためスキップ")

    log("  [3/3] バグ候補・品質・次機能の提案中...")
    try:
        suggestions, used = llm_client.chat_json(
            SYSTEM_PROMPT,
            "次のダイジェストから、(1)バグの可能性がある箇所の候補 最大5件、"
            "(2)コード品質の所見 最大5件、(3)次に実装すると良い機能の候補 最大3件 を挙げてください。"
            "構造情報しか見えていないことを踏まえ、断定は避けてください。\n\n" + digest_text,
            SUGGESTION_SCHEMA, model=model, log=log,
        )
        models_used.append(used)
    except llm_client.LlmError as e:
        log(f"  提案生成に失敗: {e}")

    return overview, priorities, suggestions, models_used


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="ローカルLLMでPythonプロジェクトを解析しMarkdownレポートを生成する")
    parser.add_argument("project", help="解析対象プロジェクトのパス")
    parser.add_argument("--model", default=llm_client.MODEL, help=f"Ollamaモデル名 (既定: {llm_client.MODEL})")
    parser.add_argument("--out", type=Path, default=None, help="レポート出力先 (既定: reports/<名前>_<日時>.md)")
    parser.add_argument("--skip-llm", action="store_true", help="LLMを使わず機械解析のみ")
    parser.add_argument("--max-files", type=int, default=200, help="解析する.pyファイルの上限")
    args = parser.parse_args(argv)

    root = Path(args.project)
    if not root.is_dir():
        print(f"エラー: ディレクトリが見つかりません: {root}", file=sys.stderr)
        return 1

    start = time.time()
    print(f"== dev-manager: {root.resolve().name} ==")

    print("[1/4] ファイル走査...")
    files = scan(root, max_files=args.max_files)
    print(f"  Pythonファイル {len(files.py_files)}件（テスト {len(files.test_files)}件）")
    if not files.py_files:
        print("エラー: Pythonファイルが見つかりません。", file=sys.stderr)
        return 1

    print("[2/4] AST解析と機械検出...")
    digests = digest_project(files.py_files, files.root)
    findings = run_detectors(digests, files)
    print(f"  TODO {len(findings.todos)}件 / スタブ {len(findings.stubs)}件 / テスト未対応 {len(findings.untested)}件")

    overview = priorities = suggestions = None
    models_used: list[str] = []
    if args.skip_llm:
        print("[3/4] LLM解析をスキップ (--skip-llm)")
    elif not llm_client.check_server():
        print("[3/4] ⚠️ Ollamaに接続できません (http://127.0.0.1:11434)。機械解析のみで続行します。")
    else:
        print(f"[3/4] ローカルLLM解析 (モデル: {args.model}、最大3回呼び出し)...")
        digest_text = build_digest_text(files, digests, findings)
        overview, priorities, suggestions, models_used = run_llm_phase(digest_text, findings, args.model)

    print("[4/4] レポート生成...")
    text = build_report(files, digests, findings, overview, priorities, suggestions, models_used)
    out_path = save_report(text, files, TOOL_DIR / "reports", args.out)

    print(f"完了 ({time.time() - start:.0f}秒): {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
