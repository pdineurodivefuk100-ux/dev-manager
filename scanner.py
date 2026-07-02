"""Project file scanner.

Walks a project directory, detects the dominant language (Python / Kotlin)
and collects source files, skipping virtualenvs, caches and build artifacts.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

EXCLUDE_DIRS = {
    ".git", ".hg", ".svn",
    ".venv", "venv", "env", ".env",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "node_modules", "build", "dist", ".idea", ".vscode",
    "site-packages", ".eggs",
    ".gradle", ".kotlin", "out",  # Android/Kotlin artifacts
}

LANG_EXTS = {".py": "python", ".kt": "kotlin"}
MAX_FILE_BYTES = 1_000_000  # skip generated/huge files


@dataclass
class ProjectFiles:
    root: Path
    language: str = "python"
    code_files: list[Path] = field(default_factory=list)
    test_files: list[Path] = field(default_factory=list)
    has_readme: bool = False
    skipped: list[str] = field(default_factory=list)

    @property
    def source_files(self) -> list[Path]:
        """Code files excluding test files."""
        tests = set(self.test_files)
        return [p for p in self.code_files if p not in tests]


def _is_test_file(path: Path, root: Path, language: str) -> bool:
    rel_parts = [p.lower() for p in path.relative_to(root).parts]
    if language == "kotlin":
        if any(part in ("test", "androidtest", "unittest", "sharedtest") for part in rel_parts[:-1]):
            return True
        return path.name.endswith(("Test.kt", "Tests.kt"))
    if any(part in ("tests", "test") for part in rel_parts[:-1]):
        return True
    name = path.name
    return name.startswith("test_") or name.endswith("_test.py")


def scan(root: Path, max_files: int = 200) -> ProjectFiles:
    root = root.resolve()
    candidates: dict[str, list[Path]] = {lang: [] for lang in LANG_EXTS.values()}
    has_readme = False
    too_large: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for name in sorted(filenames):
            if name.lower().startswith("readme"):
                has_readme = True
            lang = LANG_EXTS.get(Path(name).suffix)
            if lang is None:
                continue
            path = Path(dirpath) / name
            try:
                size = path.stat().st_size
            except OSError as e:
                too_large.append(f"{path.relative_to(root)} (stat失敗: {e.__class__.__name__})")
                continue
            if size > MAX_FILE_BYTES:
                too_large.append(f"{path.relative_to(root)} (too large)")
                continue
            candidates[lang].append(path)

    language = max(candidates, key=lambda k: len(candidates[k]))
    result = ProjectFiles(root=root, language=language, has_readme=has_readme, skipped=too_large)

    for path in candidates[language]:
        if len(result.code_files) >= max_files:
            result.skipped.append(f"{path.relative_to(root)} (max_files reached)")
            continue
        result.code_files.append(path)
        if _is_test_file(path, root, language):
            result.test_files.append(path)

    return result
