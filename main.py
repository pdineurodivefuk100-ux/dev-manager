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
from kotlin_digest import digest_kotlin_project
from report import build_issue_drafts, build_report, save_report, save_stats
from scanner import ProjectFiles, scan
from schemas import DEEP_SCHEMA, OVERVIEW_SCHEMA, PRIORITY_SCHEMA, SUGGESTION_SCHEMA

TOOL_DIR = Path(__file__).resolve().parent
MAX_DIGEST_CHARS = 16000  # keep the prompt within the model context (num_ctx=16384)
DEEP_FILE_CHARS = 8000  # per-file budget for --deep full-text analysis
OBSIDIAN_DIR = Path(r"C:\Users\youto\Documents\ClaudeCode\my-valult") / "dev-manager"

LANG_LABEL = {"python": "Python", "kotlin": "Kotlin"}

SYSTEM_PROMPT_TMPL = (
    "あなたは経験豊富なソフトウェア開発マネージャーです。"
    "{lang}プロジェクトの機械解析ダイジェストを読み、日本語で簡潔かつ具体的に答えてください。"
    "推測で断定せず、根拠が薄いものは控えめな表現にしてください。"
)


def _files_block(digests: list[FileDigest], detailed: bool) -> str:
    lines: list[str] = []
    for d in digests:
        doc = f' doc:"{d.module_doc}"' if d.module_doc else ""
        err = f" PARSE_ERROR:{d.parse_error}" if d.parse_error else ""
        n_units = len(d.functions) + sum(len(c.methods) for c in d.classes)
        if not detailed:
            lines.append(f"FILE {d.rel_path} ({d.total_lines} lines, {n_units} funcs){doc}{err}")
            continue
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
    return "\n".join(lines)


def _findings_block(findings: Findings) -> str:
    lines: list[str] = []

    def add(label: str, items: list, limit: int, fmt) -> None:
        if not items:
            return
        lines.append(f"{label}:")
        lines.extend(fmt(x) for x in items[:limit])
        if len(items) > limit:
            lines.append(f"  ...(他{len(items) - limit}件省略)")

    add("TODO_COMMENTS", findings.todos, 80, lambda t: f"  {t.rel_path}:{t.lineno} {t.tag}: {t.text}")
    add("STUB_FUNCTIONS", findings.stubs, 80, lambda s: f"  {s.rel_path}:{s.lineno} {s.qualname}")
    add("UNTESTED_PUBLIC_UNITS", findings.untested, 120, lambda g: f"  {g.rel_path}:{g.lineno} {g.qualname}")
    if not findings.has_tests:
        lines.append("NOTE: このプロジェクトにはテストファイルが存在しない")
    return "\n".join(lines)


def build_digest_text(files: ProjectFiles, digests: list[FileDigest], findings: Findings) -> str:
    """Compact, LLM-friendly plain-text digest of the whole project.

    Findings must survive truncation, so the file structure block is the part
    that degrades (detailed -> per-file one-liners -> hard cut) when the
    project is too large for the context budget.
    """
    header = f"PROJECT: {files.root.name}\n"
    findings_text = _findings_block(findings)

    # findings first: cap them so the files budget can never go negative
    # (a negative slice would trim from the END and defeat truncation entirely)
    max_findings = MAX_DIGEST_CHARS - len(header) - 2000
    if len(findings_text) > max_findings:
        findings_text = findings_text[:max_findings] + "\n...(検出結果省略)"
    budget = MAX_DIGEST_CHARS - len(header) - len(findings_text) - 20

    files_text = _files_block(digests, detailed=True)
    if len(files_text) > budget:
        files_text = _files_block(digests, detailed=False)
    if len(files_text) > budget:
        files_text = files_text[:budget] + "\n...(ファイル一覧省略)"

    return f"{header}\n{files_text}\n\n{findings_text}"


def smart_chat(system_prompt: str, user: str, schema: dict, model: str, hybrid: bool, log=print):
    """--hybrid時はClaude APIを優先し、失敗したらローカルLLMへフォールバックする。"""
    if hybrid:
        try:
            import claude_client
            return claude_client.chat_json(system_prompt, user, schema, log=log)
        except Exception as e:
            log(f"    -> Claude API失敗、ローカルLLMへフォールバック: {e}")
    return llm_client.chat_json(system_prompt, user, schema, model=model, log=log)


def run_llm_phase(digest_text: str, findings: Findings, model: str, language: str, hybrid: bool = False, log=print):
    """Three structured LLM calls: overview, prioritisation, suggestions."""
    system_prompt = SYSTEM_PROMPT_TMPL.format(lang=LANG_LABEL.get(language, language))
    models_used: list[str] = []
    overview = priorities = suggestions = None

    log("  [1/3] プロジェクト概要を生成中...")
    try:
        overview, used = llm_client.chat_json(
            system_prompt,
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
                system_prompt,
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
        suggestions, used = smart_chat(
            system_prompt,
            "次のダイジェストから、(1)バグの可能性がある箇所の候補 最大5件、"
            "(2)コード品質の所見 最大5件、(3)次に実装すると良い機能の候補 最大3件 を挙げてください。"
            "構造情報しか見えていないことを踏まえ、断定は避けてください。\n\n" + digest_text,
            SUGGESTION_SCHEMA, model=model, hybrid=hybrid, log=log,
        )
        models_used.append(used)
    except llm_client.LlmError as e:
        log(f"  提案生成に失敗: {e}")

    return overview, priorities, suggestions, models_used


def run_deep_phase(files: ProjectFiles, digests: list[FileDigest], model: str, language: str, count: int, hybrid: bool = False, log=print):
    """Full-text LLM analysis of the largest non-test source files, one call each."""
    system_prompt = SYSTEM_PROMPT_TMPL.format(lang=LANG_LABEL.get(language, language))
    test_rel = {str(p.relative_to(files.root)).replace("\\", "/") for p in files.test_files}
    candidates = sorted(
        (d for d in digests if not d.parse_error and d.rel_path not in test_rel),
        key=lambda d: d.total_lines, reverse=True,
    )[:count]

    results: list[tuple[str, dict]] = []
    models_used: list[str] = []
    for i, d in enumerate(candidates, 1):
        log(f"  [deep {i}/{len(candidates)}] {d.rel_path} を全文解析中...")
        source = (files.root / d.rel_path).read_text(encoding="utf-8", errors="replace")
        truncated = len(source) > DEEP_FILE_CHARS
        if truncated:
            source = source[:DEEP_FILE_CHARS] + "\n...(以下省略)"
        note = "このファイルは長いため途中までしか見えていません。見えない部分を欠陥として指摘しないでください。" if truncated else ""
        try:
            res, used = smart_chat(
                system_prompt,
                "次のソースファイルを読んで、要約と所見（バグの可能性・品質・改善点）を出してください。"
                f"linenoは該当行番号を入れてください。{note}\n\nFILE: {d.rel_path}\n```\n{source}\n```",
                DEEP_SCHEMA, model=model, hybrid=hybrid, log=log,
            )
            results.append((d.rel_path, res))
            models_used.append(used)
        except llm_client.LlmError as e:
            log(f"  {d.rel_path} の解析に失敗: {e}")
    return results, models_used


def detect_repo_slug(root: Path) -> str:
    """Return 'owner/repo' from the project's git remote, or '' when unavailable."""
    import re
    import subprocess
    try:
        url = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):  # TimeoutExpired is not an OSError
        return ""
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", url)
    return m.group(1) if m else ""


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="ローカルLLMでPython/Kotlinプロジェクトを解析しMarkdownレポートを生成する")
    parser.add_argument("project", help="解析対象プロジェクトのパス")
    parser.add_argument("--model", default=llm_client.MODEL, help=f"Ollamaモデル名 (既定: {llm_client.MODEL})")
    parser.add_argument("--out", type=Path, default=None, help="レポート出力先 (既定: reports/<名前>_<日時>.md)")
    parser.add_argument("--skip-llm", action="store_true", help="LLMを使わず機械解析のみ")
    parser.add_argument("--max-files", type=int, default=200, help="解析するソースファイル数の上限")
    parser.add_argument("--deep", type=int, default=0, metavar="N", help="行数上位N個の非テストファイルを全文LLM解析（1ファイル約2〜5分追加）")
    parser.add_argument("--issues", action="store_true", help="優先度付け結果からGitHub Issueドラフトを生成（作成はしない）")
    parser.add_argument("--hybrid", action="store_true", help="提案・deep解析だけClaude API(claude-opus-4-8)を使う。要ANTHROPIC_API_KEY。失敗時はローカルへ自動フォールバック")
    parser.add_argument("--obsidian", action="store_true", help=f"レポートをObsidian Vault ({OBSIDIAN_DIR}) にも保存")
    args = parser.parse_args(argv)

    root = Path(args.project)
    if not root.is_dir():
        print(f"エラー: ディレクトリが見つかりません: {root}", file=sys.stderr)
        return 1

    start = time.time()
    print(f"== dev-manager: {root.resolve().name} ==")

    print("[1/4] ファイル走査...")
    files = scan(root, max_files=args.max_files)
    lang = LANG_LABEL.get(files.language, files.language)
    print(f"  言語: {lang} / ソースファイル {len(files.code_files)}件（テスト {len(files.test_files)}件）")
    if not files.code_files:
        print("エラー: Python/Kotlinファイルが見つかりません。", file=sys.stderr)
        return 1

    print("[2/4] 構造解析と機械検出...")
    if files.language == "kotlin":
        digests = digest_kotlin_project(files.code_files, files.root)
    else:
        digests = digest_project(files.code_files, files.root)
    findings = run_detectors(digests, files)
    print(f"  TODO {len(findings.todos)}件 / スタブ {len(findings.stubs)}件 / テスト未対応 {len(findings.untested)}件")

    overview = priorities = suggestions = None
    deep_results: list[tuple[str, dict]] = []
    models_used: list[str] = []
    if args.skip_llm:
        print("[3/4] LLM解析をスキップ (--skip-llm)")
        if args.deep > 0 or args.hybrid:
            print("  ⚠️ --deep / --hybrid はLLM解析が無効のため実行されません")
    elif not llm_client.check_server():
        print("[3/4] ⚠️ Ollamaに接続できません (http://127.0.0.1:11434)。機械解析のみで続行します。")
        if args.deep > 0:
            print("  ⚠️ --deep はLLM解析が無効のため実行されません")
    else:
        print(f"[3/4] ローカルLLM解析 (モデル: {args.model}、最大3回呼び出し)...")
        digest_text = build_digest_text(files, digests, findings)
        overview, priorities, suggestions, models_used = run_llm_phase(digest_text, findings, args.model, files.language, hybrid=args.hybrid)
        if args.deep > 0:
            print(f"[3/4+] 詳細解析 (--deep {args.deep})...")
            deep_results, deep_models = run_deep_phase(files, digests, args.model, files.language, args.deep, hybrid=args.hybrid)
            models_used += deep_models

    print("[4/4] レポート生成...")
    text = build_report(files, digests, findings, overview, priorities, suggestions, models_used, deep_results)
    out_path = save_report(text, files, TOOL_DIR / "reports", args.out)
    save_stats(files, digests, findings, models_used, out_path)
    print(f"レポート: {out_path}")

    if args.obsidian:
        from datetime import datetime
        frontmatter = (
            "---\n"
            f"tags: [dev-manager, レポート]\n"
            f"project: {files.root.name}\n"
            f"date: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
            "---\n\n"
        )
        obsidian_path = OBSIDIAN_DIR / out_path.name
        obsidian_path.parent.mkdir(parents=True, exist_ok=True)
        obsidian_path.write_text(frontmatter + text, encoding="utf-8")
        print(f"Obsidian: {obsidian_path}")

    if args.issues:
        drafts = build_issue_drafts(files.root.name, priorities, suggestions, detect_repo_slug(files.root))
        if drafts:
            issues_path = out_path.with_name(out_path.stem + "_issues.md")
            issues_path.write_text(drafts, encoding="utf-8")
            print(f"Issueドラフト: {issues_path}（作成はしていません。中身を確認して gh コマンドで登録してください）")
        else:
            print("Issueドラフト: 対象なし（LLMの優先度付け・バグ候補が空）")

    print(f"完了 ({time.time() - start:.0f}秒)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
