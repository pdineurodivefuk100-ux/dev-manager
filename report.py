"""Markdown report assembly.

Takes mechanical findings + LLM JSON results and renders one report file.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from detect import Findings
from digest import FileDigest
from scanner import ProjectFiles

PRIORITY_MARK = {"high": "🔴 高", "medium": "🟡 中", "low": "🟢 低"}
KIND_LABEL = {"todo": "TODO", "stub": "未実装スタブ", "test_gap": "テスト不足"}


def _section_overview(overview: dict | None) -> list[str]:
    lines = ["## 📋 プロジェクト概要", ""]
    if not overview:
        lines.append("（LLM解析なし）")
        return lines
    lines.append(overview.get("summary", ""))
    lines.append("")
    lines.append(f"**目的**: {overview.get('purpose', '')}")
    comps = overview.get("main_components") or []
    if comps:
        lines += ["", "| コンポーネント | 役割 |", "|---|---|"]
        lines += [f"| `{c.get('name', '')}` | {c.get('role', '')} |" for c in comps]
    return lines


def _section_findings(findings: Findings, priorities: dict | None) -> list[str]:
    lines = ["## 🚧 未完成・TODO・テスト不足", ""]
    lines.append(
        f"機械検出: TODOコメント **{len(findings.todos)}件** / "
        f"未実装スタブ **{len(findings.stubs)}件** / "
        f"テスト未対応の公開関数・クラス **{len(findings.untested)}件**"
        f"（テスト対応済み {findings.tested_count}件）"
    )
    if not findings.has_tests:
        lines.append("")
        lines.append("⚠️ **テストファイルが1つも見つかりませんでした。**")

    if priorities and priorities.get("items"):
        lines += ["", "### LLMによる優先度付け", "", "| 優先度 | 種別 | 項目 | 場所 | 理由 |", "|---|---|---|---|---|"]
        order = {"high": 0, "medium": 1, "low": 2}
        items = sorted(priorities["items"], key=lambda x: order.get(x.get("priority"), 9))
        for it in items:
            lines.append(
                f"| {PRIORITY_MARK.get(it.get('priority'), it.get('priority', ''))} "
                f"| {KIND_LABEL.get(it.get('kind'), it.get('kind', ''))} "
                f"| {it.get('title', '')} | `{it.get('location', '')}` | {it.get('reason', '')} |"
            )

    if findings.todos:
        lines += ["", "<details><summary>TODOコメント一覧（機械検出）</summary>", ""]
        lines += [f"- `{t.rel_path}:{t.lineno}` **{t.tag}** {t.text}" for t in findings.todos]
        lines += ["", "</details>"]
    if findings.stubs:
        lines += ["", "<details><summary>未実装スタブ一覧（機械検出）</summary>", ""]
        lines += [f"- `{s.rel_path}:{s.lineno}` `{s.qualname}`" for s in findings.stubs]
        lines += ["", "</details>"]
    if findings.untested:
        lines += ["", "<details><summary>テスト未対応の公開関数・クラス（機械検出）</summary>", ""]
        lines += [f"- `{g.rel_path}:{g.lineno}` `{g.qualname}`" for g in findings.untested]
        lines += ["", "</details>"]
    return lines


def _section_suggestions(suggestions: dict | None) -> list[str]:
    lines = ["## 💡 バグ候補・品質所見・次の機能（LLMによる候補）", ""]
    lines.append("> ⚠️ 以下はローカルLLMが挙げた **候補** です。確定的な指摘ではないので、必ず自分で確認してください。")
    if not suggestions:
        lines += ["", "（LLM解析なし）"]
        return lines

    bugs = suggestions.get("bug_candidates") or []
    if bugs:
        lines += ["", "### 🐛 バグ候補"]
        lines += [f"- `{b.get('location', '')}` — {b.get('description', '')}" for b in bugs]
    notes = suggestions.get("quality_notes") or []
    if notes:
        lines += ["", "### 🧹 コード品質の所見"]
        lines += [f"- {n}" for n in notes]
    feats = suggestions.get("next_features") or []
    if feats:
        lines += ["", "### 🚀 次に実装すべき機能の候補"]
        lines += [f"- **{f.get('title', '')}** — {f.get('reason', '')}" for f in feats]
    return lines


def _section_files(digests: list[FileDigest]) -> list[str]:
    lines = ["## 📁 ファイル別サマリー（機械解析）", "", "| ファイル | 行数 | 関数 | クラス | 概要 |", "|---|---|---|---|---|"]
    for d in digests:
        n_funcs = len(d.functions) + sum(len(c.methods) for c in d.classes)
        note = d.parse_error or d.module_doc
        lines.append(f"| `{d.rel_path}` | {d.total_lines} | {n_funcs} | {len(d.classes)} | {note} |")
    return lines


def build_report(
    files: ProjectFiles,
    digests: list[FileDigest],
    findings: Findings,
    overview: dict | None,
    priorities: dict | None,
    suggestions: dict | None,
    models_used: list[str],
) -> str:
    now = datetime.now()
    total_lines = sum(d.total_lines for d in digests)
    parts: list[str] = [
        f"# 🩺 dev-manager レポート: {files.root.name}",
        "",
        f"- 対象: `{files.root}`",
        f"- 実行日時: {now.strftime('%Y-%m-%d %H:%M')}",
        f"- 使用モデル: {', '.join(sorted(set(models_used))) if models_used else 'なし（--skip-llm）'}",
        f"- 言語: {files.language} / ソースファイル: {len(files.code_files)}件（うちテスト {len(files.test_files)}件）/ 合計 {total_lines:,} 行",
        f"- README: {'あり' if files.has_readme else '⚠️ なし'}",
    ]
    if files.skipped:
        parts.append(f"- スキップ: {len(files.skipped)}件")
    parts.append("")
    parts += _section_overview(overview)
    parts.append("")
    parts += _section_findings(findings, priorities)
    parts.append("")
    parts += _section_suggestions(suggestions)
    parts.append("")
    parts += _section_files(digests)
    parts.append("")
    return "\n".join(parts)


def save_report(text: str, files: ProjectFiles, out_dir: Path, out_path: Path | None = None) -> Path:
    if out_path is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        out_path = out_dir / f"{files.root.name}_{stamp}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    return out_path
