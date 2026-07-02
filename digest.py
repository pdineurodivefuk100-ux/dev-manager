"""AST-based code digest.

Parses each Python file with the standard `ast` module and extracts
a compact structural summary (functions, classes, docstrings, stubs).
No LLM involved here - this is the mechanical half of the pipeline.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FunctionInfo:
    name: str
    lineno: int
    args: list[str]
    has_docstring: bool
    body_lines: int
    is_stub: bool  # body is only pass / ... / raise NotImplementedError
    is_private: bool = False


@dataclass
class ClassInfo:
    name: str
    lineno: int
    has_docstring: bool
    methods: list[FunctionInfo] = field(default_factory=list)
    is_private: bool = False


@dataclass
class FileDigest:
    rel_path: str
    total_lines: int
    module_doc: str
    functions: list[FunctionInfo] = field(default_factory=list)
    classes: list[ClassInfo] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    parse_error: str = ""


def _is_stub_body(body: list[ast.stmt]) -> bool:
    stmts = [s for s in body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str))]
    if not stmts:
        return True  # docstring only
    if len(stmts) != 1:
        return False
    stmt = stmts[0]
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    if isinstance(stmt, ast.Raise):
        exc = stmt.exc
        name = ""
        if isinstance(exc, ast.Call) and isinstance(exc.func, ast.Name):
            name = exc.func.id
        elif isinstance(exc, ast.Name):
            name = exc.id
        return name == "NotImplementedError"
    return False


def _function_info(node: ast.FunctionDef | ast.AsyncFunctionDef, source_lines: int) -> FunctionInfo:
    end = getattr(node, "end_lineno", node.lineno) or node.lineno
    args = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
    if node.args.vararg:
        args.append("*" + node.args.vararg.arg)
    if node.args.kwarg:
        args.append("**" + node.args.kwarg.arg)
    return FunctionInfo(
        name=node.name,
        lineno=node.lineno,
        args=args,
        has_docstring=ast.get_docstring(node) is not None,
        body_lines=end - node.lineno + 1,
        is_stub=_is_stub_body(node.body),
        is_private=node.name.startswith("_"),
    )


def digest_file(path: Path, root: Path) -> FileDigest:
    rel = str(path.relative_to(root)).replace("\\", "/")
    try:
        # utf-8-sig: strip a BOM if present — ast.parse rejects a leading U+FEFF
        source = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as e:
        return FileDigest(rel_path=rel, total_lines=0, module_doc="", parse_error=str(e))

    lines = source.count("\n") + 1
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return FileDigest(rel_path=rel, total_lines=lines, module_doc="", parse_error=f"SyntaxError: {e}")

    doc = (ast.get_docstring(tree) or "").strip().splitlines()
    result = FileDigest(rel_path=rel, total_lines=lines, module_doc=doc[0] if doc else "")

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.Import):
                result.imports.extend(a.name for a in node.names)
            elif node.module:
                result.imports.append(node.module)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result.functions.append(_function_info(node, lines))
        elif isinstance(node, ast.ClassDef):
            cls = ClassInfo(
                name=node.name,
                lineno=node.lineno,
                has_docstring=ast.get_docstring(node) is not None,
                is_private=node.name.startswith("_"),
            )
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    cls.methods.append(_function_info(sub, lines))
            result.classes.append(cls)

    return result


def digest_project(py_files: list[Path], root: Path) -> list[FileDigest]:
    return [digest_file(p, root) for p in py_files]
