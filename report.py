"""Markdown report assembly.

Takes mechanical findings + LLM JSON results and renders one report file,
plus optional issue drafts and a stats JSON sidecar for the Streamlit viewer.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from detect import Findings
from digest import FileDigest
from scanner import ProjectFiles

PRIORITY_MARK = {"high": "🔴 高", "medium": "🟡 中", "low": "🟢 低"}
KIND_LABEL = {"todo": "TODO", "stub": "未実装スタブ", "test_gap": "テスト不足"}


def _md(text, cell: bool = False) -> str:
    """LLM出力やコード由来テキストがMarkdown表を壊したりHTMLとして描画されないよう無害化する。"""
    s = str(text).replace("<", "&lt;")
    if cell:
        s = s.replace("|", "\\|").replace("\n", " ")
    return s


def _section_overview(overview: dict | None) -> list[str]:
    lines = ["## 📋 プロジェクト概要", ""]
    if not overview:
        lines.append("（LLM解析なし）")
        return lines
    lines.append(_md(overview.get("summary", "")))
    lines.append("")
    lines.append(f"**目的**: {_md(overview.get('purpose', ''))}")
    comps = overview.get("main_components") or []
    if comps:
        lines += ["", "| コンポーネント | 役割 |", "|---|---|"]
        lines += [f"| `{_md(c.get('name', ''), cell=True)}` | {_md(c.get('role', ''), cell=True)} |" for c in comps]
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
                f"| {_md(it.get('title', ''), cell=True)} | `{_md(it.get('location', ''), cell=True)}` "
                f"| {_md(it.get('reason', ''), cell=True)} |"
            )

    if findings.todos:
        lines += ["", "<details><summary>TODOコメント一覧（機械検出）</summary>", ""]
        lines += [f"- `{t.rel_path}:{t.lineno}` **{t.tag}** {_md(t.text, cell=True)}" for t in findings.todos]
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
        lines += [f"- `{_md(b.get('location', ''), cell=True)}` — {_md(b.get('description', ''))}" for b in bugs]
    notes = suggestions.get("quality_notes") or []
    if notes:
        lines += ["", "### 🧹 コード品質の所見"]
        lines += [f"- {_md(n)}" for n in notes]
    feats = suggestions.get("next_features") or []
    if feats:
        lines += ["", "### 🚀 次に実装すべき機能の候補"]
        lines += [f"- **{_md(f.get('title', ''))}** — {_md(f.get('reason', ''))}" for f in feats]
    return lines


DEEP_KIND = {"bug": "🐛 バグ候補", "quality": "🧹 品質", "improvement": "✨ 改善"}


def _section_deep(deep_results: list[tuple[str, dict]]) -> list[str]:
    lines = ["## 🔬 詳細解析（--deep・全文読み込み）", ""]
    lines.append("> ⚠️ 行数上位ファイルの全文をLLMが読んだ所見です。候補として扱ってください。")
    for rel_path, res in deep_results:
        lines += ["", f"### `{rel_path}`", "", _md(res.get("file_summary", ""))]
        findings = res.get("findings") or []
        if findings:
            lines.append("")
            lines += [
                f"- {DEEP_KIND.get(f.get('kind'), f.get('kind', ''))} `L{f.get('lineno', '?')}` — {_md(f.get('description', ''))}"
                for f in findings
            ]
    return lines


def _section_files(digests: list[FileDigest]) -> list[str]:
    lines = ["## 📁 ファイル別サマリー（機械解析）", "", "| ファイル | 行数 | 関数 | クラス | 概要 |", "|---|---|---|---|---|"]
    for d in digests:
        n_funcs = len(d.functions) + sum(len(c.methods) for c in d.classes)
        note = d.parse_error or d.module_doc
        lines.append(f"| `{d.rel_path}` | {d.total_lines} | {n_funcs} | {len(d.classes)} | {_md(note, cell=True)} |")
    return lines


def build_report(
    files: ProjectFiles,
    digests: list[FileDigest],
    findings: Findings,
    overview: dict | None,
    priorities: dict | None,
    suggestions: dict | None,
    models_used: list[str],
    deep_results: list[tuple[str, dict]] | None = None,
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
    if deep_results:
        parts += _section_deep(deep_results)
        parts.append("")
    parts += _section_files(digests)
    parts.append("")
    return "\n".join(parts)


def save_report(text: str, files: ProjectFiles, out_dir: Path, out_path: Path | None = None) -> Path:
    if out_path is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = out_dir / f"{files.root.name}_{stamp}.md"
        n = 1
        while out_path.exists():  # never overwrite a previous run silently
            out_path = out_dir / f"{files.root.name}_{stamp}_{n}.md"
            n += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    return out_path


def save_stats(files: ProjectFiles, digests: list[FileDigest], findings: Findings,
               models_used: list[str], report_path: Path) -> Path:
    """JSON sidecar next to the report; the Streamlit viewer reads these for history."""
    stats = {
        "project": files.root.name,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "language": files.language,
        "source_files": len(files.code_files),
        "test_files": len(files.test_files),
        "total_lines": sum(d.total_lines for d in digests),
        "todos": len(findings.todos),
        "stubs": len(findings.stubs),
        "untested": len(findings.untested),
        "tested": findings.tested_count,
        "models": sorted(set(models_used)),
        "report_file": report_path.name,
    }
    stats_path = report_path.with_suffix(".json")
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    return stats_path


ISSUE_LABEL = {"todo": "todo", "stub": "unimplemented", "test_gap": "test"}


def build_issue_drafts(project_name: str, priorities: dict | None,
                       suggestions: dict | None, repo_slug: str = "") -> str:
    """Issue draft markdown. Drafts only - nothing is sent to GitHub."""
    entries: list[tuple[str, str, list[str]]] = []  # (title, body, labels)

    for it in (priorities or {}).get("items", []):
        if it.get("priority") not in ("high", "medium"):
            continue
        title = it.get("title", "")
        body = [
            f"**場所**: `{it.get('location', '')}`",
            f"**種別**: {KIND_LABEL.get(it.get('kind'), it.get('kind', ''))} / 優先度: {it.get('priority')}",
            "",
            it.get("reason", ""),
            "",
            "---",
            "_dev-manager のローカルLLM解析による候補です。着手前に妥当性を確認してください。_",
        ]
        entries.append((title, "\n".join(body), [f"priority:{it.get('priority')}", ISSUE_LABEL.get(it.get("kind"), "task")]))

    for b in (suggestions or {}).get("bug_candidates", []):
        title = f"バグ候補の調査: {b.get('location', '')}"
        body = [
            f"**場所**: `{b.get('location', '')}`",
            "",
            b.get("description", ""),
            "",
            "---",
            "_dev-manager のローカルLLM解析による候補です。実在するか確認のうえ対応を判断してください。_",
        ]
        entries.append((title, "\n".join(body), ["bug-candidate"]))

    if not entries:
        return ""

    lines = [
        f"# 📮 Issueドラフト: {project_name}",
        "",
        f"生成: {datetime.now().strftime('%Y-%m-%d %H:%M')} / {len(entries)}件",
        "",
        "> ⚠️ これは**ドラフト**です。GitHubには登録されていません。",
        "> 内容を確認・編集してから、各Issueの末尾にある gh コマンドで登録してください。",
    ]
    for i, (title, body, labels) in enumerate(entries, 1):
        lines += ["", "---", "", f"## Issue案 {i}: {title}", "", f"ラベル案: {', '.join('`' + l + '`' for l in labels)}", "", body, ""]
        if repo_slug:
            # PowerShell double-quoted string: neutralise " ` $ so the example is paste-safe
            safe_title = title.replace('"', "'").replace("`", "'").replace("$", "`$")
            lines += ["```powershell", f'gh issue create --repo {repo_slug} --title "{safe_title}" --body "<上の本文を貼る>"', "```"]
    if not repo_slug:
        lines += ["", "（対象プロジェクトにGitHubリモートが見つからなかったため、ghコマンド例は省略）"]
    return "\n".join(lines) + "\n"
