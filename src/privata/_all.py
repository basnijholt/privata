"""Read and classify Python module __all__ declarations."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Literal, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterator

_ALL_MUTATORS = {
    "add",
    "append",
    "clear",
    "difference_update",
    "discard",
    "extend",
    "insert",
    "intersection_update",
    "pop",
    "remove",
    "reverse",
    "sort",
    "symmetric_difference_update",
    "update",
}


class _AllDeclaration(NamedTuple):
    status: Literal["missing", "literal", "non_literal"]
    names: set[str] | None
    lineno: int


def all_declaration(tree: ast.Module, *, strict: bool = False) -> _AllDeclaration:
    """Read the first direct assignment, or require a single unconditional write."""
    if strict:
        return _strict_all_declaration(tree)
    for node in tree.body:
        targets, value = _all_write(node)
        if value is not None and any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in targets
        ):
            return _declaration_from_value(value, node.lineno, strict=False)
    return _AllDeclaration("missing", None, 1)


def _strict_all_declaration(tree: ast.Module) -> _AllDeclaration:
    decl = _AllDeclaration("missing", None, 1)
    annotation_lineno: int | None = None
    for node, nested in _module_scope_statements(tree, nested=False):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any(
            (alias.asname or alias.name.partition(".")[0]) == "__all__" for alias in node.names
        ):
            return _AllDeclaration("non_literal", None, node.lineno)
        targets, value = _all_write(node)
        all_targets = [target for target in targets if _targets_all(target)]
        if not all_targets:
            continue
        if isinstance(node, ast.AnnAssign) and value is None:
            annotation_lineno = annotation_lineno or node.lineno
            continue
        if (
            nested
            or decl.status == "literal"
            or len(all_targets) != 1
            or not isinstance(all_targets[0], ast.Name)
        ):
            return _AllDeclaration("non_literal", None, node.lineno)
        decl = _declaration_from_value(value, node.lineno, strict=True)
        if decl.status == "non_literal":
            return decl
    if decl.status == "missing" and annotation_lineno is not None:
        return _AllDeclaration("non_literal", None, annotation_lineno)
    return decl


def _declaration_from_value(
    value: ast.expr | None,
    lineno: int,
    *,
    strict: bool,
) -> _AllDeclaration:
    names = _strings_from_node(value, strict=strict)
    return _AllDeclaration("non_literal" if names is None else "literal", names, lineno)


def _module_scope_statements(
    parent: ast.AST,
    *,
    nested: bool,
) -> Iterator[tuple[ast.stmt, bool]]:
    """Walk module-scope statement blocks, including try/try* handlers and match cases."""
    if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return
    for child in ast.iter_child_nodes(parent):
        if isinstance(child, ast.stmt):
            yield child, nested
        if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
            yield from _module_scope_statements(child, nested=True)


def _all_write(node: ast.stmt) -> tuple[list[ast.expr], ast.expr | None]:
    match node:
        case ast.Assign(targets=targets, value=value):
            return targets, value
        case ast.AnnAssign(target=target, value=value):
            return [target], value
        case ast.AugAssign(target=target):
            return [target], None
        case ast.Delete(targets=targets):
            return targets, None
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=target, attr=method))) if (
            method in _ALL_MUTATORS
        ):
            return [target], None
        case _:
            return [], None


def _targets_all(target: ast.expr) -> bool:
    match target:
        case ast.Name(id=name):
            return name == "__all__"
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            return any(_targets_all(elt) for elt in elts)
        case ast.Starred(value=value) | ast.Subscript(value=value) | ast.Attribute(value=value):
            return _targets_all(value)
        case _:
            return False


def _strings_from_node(node: ast.expr | None, *, strict: bool) -> set[str] | None:
    if isinstance(node, (ast.List, ast.Tuple)) or (not strict and isinstance(node, ast.Set)):
        names: set[str] = set()
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                names.add(elt.value)
            else:
                return None
        return names
    return None
