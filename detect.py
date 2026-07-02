"""Mechanical detectors: TODO comments, stub functions, test coverage gaps.

Everything here is deterministic. The LLM only prioritises and comments
on what these detectors find.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from digest import FileDigest
from scanner import ProjectFiles

TODO_RE = re.compile(r"(?:#|//)\s*(TODO|FIXME|HACK|XXX)\b[:\s]*(.*)", re.IGNORECASE)


@dataclass
class TodoItem:
    rel_path: str
    lineno: int
    tag: str
    text: str


@dataclass
class StubItem:
    rel_path: str
    lineno: int
    qualname: str  # "ClassName.method" or "function"


@dataclass
class TestGap:
    rel_path: str
    qualname: str
    lineno: int


@dataclass
class Findings:
    todos: list[TodoItem] = field(default_factory=list)
    stubs: list[StubItem] = field(default_factory=list)
    untested: list[TestGap] = field(default_factory=list)
    tested_count: int = 0
    has_tests: bool = False


def _safe_read(path: Path) -> str:
    """Files can vanish or be locked mid-scan (OneDrive placeholders, AV locks) — skip, don't crash."""
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def find_todos(files: ProjectFiles) -> list[TodoItem]:
    items: list[TodoItem] = []
    for path in files.code_files:
        rel = str(path.relative_to(files.root)).replace("\\", "/")
        for i, line in enumerate(_safe_read(path).splitlines(), start=1):
            m = TODO_RE.search(line)
            if m:
                items.append(TodoItem(rel, i, m.group(1).upper(), m.group(2).strip()[:120]))
    return items


def find_stubs(digests: list[FileDigest]) -> list[StubItem]:
    items: list[StubItem] = []
    for d in digests:
        for fn in d.functions:
            if fn.is_stub:
                items.append(StubItem(d.rel_path, fn.lineno, fn.name))
        for cls in d.classes:
            for m in cls.methods:
                if m.is_stub:
                    items.append(StubItem(d.rel_path, m.lineno, f"{cls.name}.{m.name}"))
    return items


def _public_units(digests: list[FileDigest], test_rel_paths: set[str]):
    """Yield (rel_path, qualname, lineno) for public functions/classes in source files."""
    for d in digests:
        if d.rel_path in test_rel_paths:
            continue
        for fn in d.functions:
            if not fn.is_private:
                yield d.rel_path, fn.name, fn.lineno
        for cls in d.classes:
            if not cls.is_private:
                yield d.rel_path, cls.name, cls.lineno


def find_test_gaps(digests: list[FileDigest], files: ProjectFiles) -> tuple[list[TestGap], int, bool]:
    """Heuristic: a unit counts as tested if its name appears in any test file."""
    test_rel = {str(p.relative_to(files.root)).replace("\\", "/") for p in files.test_files}
    # one identifier-set pass instead of one regex scan per unit (O(units × source) otherwise)
    test_identifiers: set[str] = set()
    for p in files.test_files:
        test_identifiers.update(re.findall(r"\w+", _safe_read(p)))

    gaps: list[TestGap] = []
    tested = 0
    for rel_path, qualname, lineno in _public_units(digests, test_rel):
        if qualname in test_identifiers:
            tested += 1
        else:
            gaps.append(TestGap(rel_path, qualname, lineno))
    return gaps, tested, bool(files.test_files)


def run_detectors(digests: list[FileDigest], files: ProjectFiles) -> Findings:
    todos = find_todos(files)
    stubs = find_stubs(digests)
    gaps, tested, has_tests = find_test_gaps(digests, files)
    return Findings(todos=todos, stubs=stubs, untested=gaps, tested_count=tested, has_tests=has_tests)
