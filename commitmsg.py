"""commitmsg: suggest a Conventional Commits message from a project's git diff.

Usage:
    python commitmsg.py <project_path> [--model MODEL]

Reads the staged diff (falls back to the unstaged diff), sends it to the
local LLM and prints a ready-to-use commit message. Nothing is committed.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import llm_client
from schemas import COMMIT_SCHEMA

MAX_DIFF_CHARS = 12000

SYSTEM_PROMPT = (
    "あなたは経験豊富なソフトウェアエンジニアです。"
    "git diff を読み、Conventional Commits 形式のコミットメッセージを日本語で提案してください。"
    "差分に実際に含まれる変更だけを説明し、推測で機能を書かないでください。"
)


class GitError(RuntimeError):
    pass


def _git(root: Path, *args: str) -> str:
    """Run git and return stdout; surface real git failures instead of an empty string."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
    except FileNotFoundError as e:
        raise GitError("git コマンドが見つかりません（PATHを確認してください）") from e
    except (subprocess.SubprocessError, OSError) as e:
        raise GitError(f"git 実行に失敗: {e}") from e
    if result.returncode != 0:
        raise GitError(f"git {' '.join(args)} が失敗 (exit {result.returncode}): {result.stderr.strip()}")
    return result.stdout


def is_git_repo(root: Path) -> bool:
    """Works from subdirectories too — unlike checking for root/.git directly."""
    try:
        return _git(root, "rev-parse", "--is-inside-work-tree").strip() == "true"
    except GitError:
        return False


def get_diff(root: Path) -> tuple[str, str]:
    """Return (diff_text, scope) where scope is 'staged' or 'unstaged'."""
    staged = _git(root, "diff", "--staged")
    if staged.strip():
        return staged, "staged"
    return _git(root, "diff"), "unstaged"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="git diffからコミットメッセージをローカルLLMで提案する")
    parser.add_argument("project", help="gitリポジトリのパス")
    parser.add_argument("--model", default=llm_client.MODEL, help=f"Ollamaモデル名 (既定: {llm_client.MODEL})")
    args = parser.parse_args(argv)

    root = Path(args.project)
    if not root.is_dir():
        print(f"エラー: ディレクトリが見つかりません: {root}", file=sys.stderr)
        return 1
    try:
        if not is_git_repo(root):
            print(f"エラー: gitリポジトリではありません: {root}", file=sys.stderr)
            return 1
        diff, scope = get_diff(root)
        if not diff.strip():
            print("変更がありません（staged/unstagedとも差分なし）。")
            return 0
        if len(diff) > MAX_DIFF_CHARS:
            stat = _git(root, "diff", "--stat", *(["--staged"] if scope == "staged" else []))
            diff = f"(差分が大きいため先頭のみ)\n--stat:\n{stat}\n\n{diff[:MAX_DIFF_CHARS]}\n...(以下省略)"
    except GitError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1

    if not llm_client.check_server():
        print("エラー: Ollamaに接続できません (http://127.0.0.1:11434)。", file=sys.stderr)
        return 1

    print(f"対象: {scope} diff ({len(diff):,}字) / モデル: {args.model}")
    try:
        result, _ = llm_client.chat_json(
            SYSTEM_PROMPT,
            f"次のdiffに対するコミットメッセージを提案してください。\n\n{diff}",
            COMMIT_SCHEMA, model=args.model,
        )
    except llm_client.LlmError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1

    subject = f"{result.get('type', 'chore')}: {result.get('subject', '').strip()}"
    body = result.get("body", "").strip()
    print("\n----- 提案メッセージ -----")
    print(subject)
    if body:
        print()
        print(body)
    print("--------------------------")
    print("\n使用例:")
    print(f'  git -C "{root}" commit -m "{subject}"' + (' -m "<本文>"' if body else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
