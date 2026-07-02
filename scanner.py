"""Project file scanner.

Walks a project directory and collects Python source files,
skipping virtualenvs, caches and build artifacts.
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
}

MAX_FILE_BYTES = 1_000_000  # skip generated/huge files


@dataclass
class ProjectFiles:
    root: Path
    py_files: list[Path] = field(default_factory=list)
    test_files: list[Path] = field(default_factory=list)
    has_readme: bool = False
    skipped: list[str] = field(default_factory=list)

    @property
    def source_files(self) -> list[Path]:
        """Python files excluding test files."""
        tests = set(self.test_files)
        return [p for p in self.py_files if p not in tests]


def _is_test_file(path: Path, root: Path) -> bool:
    rel_parts = path.relative_to(root).parts
    if any(part in ("tests", "test") for part in rel_parts[:-1]):
        return True
    name = path.name
    return name.startswith("test_") or name.endswith("_test.py")


def scan(root: Path, max_files: int = 200) -> ProjectFiles:
    root = root.resolve()
    result = ProjectFiles(root=root)

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if name.lower().startswith("readme"):
                result.has_readme = True
            if not name.endswith(".py"):
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                result.skipped.append(f"{path.relative_to(root)} (too large)")
                continue
            if len(result.py_files) >= max_files:
                result.skipped.append(f"{path.relative_to(root)} (max_files reached)")
                continue
            result.py_files.append(path)
            if _is_test_file(path, root):
                result.test_files.append(path)

    return result
