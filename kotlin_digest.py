"""Regex-based Kotlin structural digest.

Kotlin has no stdlib parser equivalent to Python's `ast`, so this module
approximates structure with line-based regex:
- top-level vs member is decided by indentation relative to the enclosing class
- a function counts as a stub when TODO(...) appears in its first lines
Results reuse the FileDigest dataclasses so the rest of the pipeline is shared.
"""
from __future__ import annotations

import re
from pathlib import Path

from digest import ClassInfo, FileDigest, FunctionInfo

MODIFIERS = (
    r"(?:(?:public|private|internal|protected|override|open|final|abstract|"
    r"suspend|inline|noinline|operator|infix|external|tailrec|actual|expect|"
    r"data|sealed|enum|annotation|inner|companion|lateinit)\s+)*"
)
CLASS_RE = re.compile(rf"^(\s*){MODIFIERS}(?:class|object|interface)\s+(\w+)")
FUN_RE = re.compile(rf"^(\s*){MODIFIERS}fun\s+(?:<[^>]*>\s+)?(?:[\w?.<>]+\.)?(\w+)\s*\(")
IMPORT_RE = re.compile(r"^import\s+([\w.]+)")
ARGS_RE = re.compile(r"\(([^)]*)\)")
STUB_LOOKAHEAD = 3  # lines searched for TODO(...) after a fun declaration


def _parse_args(line: str) -> list[str]:
    m = ARGS_RE.search(line)
    if not m or not m.group(1).strip():
        return []
    names = []
    for part in m.group(1).split(","):
        name = part.split(":")[0].strip().split(" ")[-1]
        if name and name.isidentifier():
            names.append(name)
    return names


def _has_kdoc(lines: list[str], index: int) -> bool:
    i = index - 1
    while i >= 0 and lines[i].strip().startswith("@"):  # skip annotations
        i -= 1
    return i >= 0 and lines[i].strip().endswith("*/")


def _is_stub(lines: list[str], index: int) -> bool:
    head = " ".join(lines[index:index + STUB_LOOKAHEAD])
    return bool(re.search(r"\bTODO\s*\(", head))


def _body_lines(lines: list[str], index: int, indent: int) -> int:
    for j in range(index + 1, len(lines)):
        m = CLASS_RE.match(lines[j]) or FUN_RE.match(lines[j])
        if m and len(m.group(1)) <= indent:
            return j - index
    return len(lines) - index


def digest_kotlin_file(path: Path, root: Path) -> FileDigest:
    rel = str(path.relative_to(root)).replace("\\", "/")
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return FileDigest(rel_path=rel, total_lines=0, module_doc="", parse_error=str(e))

    lines = source.splitlines()
    result = FileDigest(rel_path=rel, total_lines=len(lines), module_doc="")

    kdoc = re.search(r"/\*\*\s*\n?\s*\*?\s*([^\n*].*)", source)
    if kdoc:
        result.module_doc = kdoc.group(1).strip()[:80]

    class_stack: list[tuple[int, ClassInfo]] = []  # (indent, class)
    for i, line in enumerate(lines):
        m_import = IMPORT_RE.match(line)
        if m_import:
            result.imports.append(m_import.group(1))
            continue

        m_class = CLASS_RE.match(line)
        if m_class:
            indent = len(m_class.group(1))
            while class_stack and class_stack[-1][0] >= indent:
                class_stack.pop()
            is_private = bool(re.match(r"^\s*private\b", line))
            cls = ClassInfo(name=m_class.group(2), lineno=i + 1, has_docstring=_has_kdoc(lines, i), is_private=is_private)
            result.classes.append(cls)
            class_stack.append((indent, cls))
            continue

        m_fun = FUN_RE.match(line)
        if m_fun:
            indent = len(m_fun.group(1))
            while class_stack and class_stack[-1][0] >= indent:
                class_stack.pop()
            fn = FunctionInfo(
                name=m_fun.group(2),
                lineno=i + 1,
                args=_parse_args(line),
                has_docstring=_has_kdoc(lines, i),
                body_lines=_body_lines(lines, i, indent),
                is_stub=_is_stub(lines, i),
                is_private=bool(re.match(r"^\s*private\b", line)),
            )
            if class_stack:
                class_stack[-1][1].methods.append(fn)
            else:
                result.functions.append(fn)

    return result


def digest_kotlin_project(files: list[Path], root: Path) -> list[FileDigest]:
    return [digest_kotlin_file(p, root) for p in files]
