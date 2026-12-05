"""Module-scope bindings and the provenance of imported names."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple

from privata._imports import resolve_import_source
from privata._modules import dotted_name

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class _ModuleBindings(NamedTuple):
    defined: set[str]
    imported: set[str]
    sources: dict[str, tuple[str, str]]


def module_prefixes(modules: Iterable[str]) -> set[str]:
    """Find strict dotted prefixes, including namespace packages with no file."""
    return {name[:i] for name in modules for i, char in enumerate(name) if char == "."}


def module_scope(node: ast.AST) -> Iterator[ast.AST]:
    """Walk bindings in this scope without entering a nested scope's body."""
    yield node
    if isinstance(node, (*_DEFINITIONS, ast.Lambda, *_COMPREHENSIONS)):
        return
    if isinstance(node, ast.AnnAssign) and node.value is None:
        yield from module_scope(node.annotation)
        return
    for child in ast.iter_child_nodes(node):
        yield from module_scope(child)


def bound_name(node: ast.AST) -> str | None:
    """Read a single syntactic binding, including captures without an ast.Name."""
    match node:
        case ast.Name(id=name, ctx=ast.Store()) | ast.ExceptHandler(name=name):
            return name
        case ast.MatchAs(name=name) | ast.MatchStar(name=name) | ast.MatchMapping(rest=name):
            return name
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return name
        case _:
            return None


def import_bindings(
    node: ast.Import | ast.ImportFrom, package: tuple[str, ...]
) -> Iterator[tuple[ast.alias, str, str | None]]:
    """Yield the alias, its local name, and its absolute dotted target if known."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            local = alias.asname or alias.name.partition(".")[0]
            yield alias, local, alias.name if alias.asname else local
    elif node.level or node.module != "__future__":
        source = resolve_import_source(package, node.level, node.module)
        for alias in node.names:
            yield alias, alias.asname or alias.name, f"{source}.{alias.name}" if source else None


def _assignments(node: ast.AST) -> Iterator[tuple[str, str, str]]:
    match node:
        case ast.Assign(targets=targets, value=value):
            pass
        case ast.AnnAssign(target=target, value=ast.expr() as value):
            targets = [target]
        case _:
            return
    if path := dotted_name(value):
        root, _, tail = path.partition(".")
        for item in targets:
            if isinstance(item, ast.Name):
                yield item.id, root, tail


def module_bindings(
    tree: ast.Module, module: str, package: tuple[str, ...], known: set[str]
) -> _ModuleBindings:
    """Separate local definitions from imports and aliases to those imports."""
    defined: set[str] = set()
    imported: set[str] = set()
    project_aliases: dict[str, str] = {}
    sources: dict[str, tuple[str, str]] = {}
    assignments: list[tuple[str, str, str]] = []
    for node in module_scope(tree):
        if name := bound_name(node):
            defined.add(name)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for _, local, path in import_bindings(node, package):
                imported.add(local)
                if path is not None:
                    sources[local] = _symbol_path(path)
                if path is not None and path in known:
                    project_aliases[local] = path
        assignments.extend(_assignments(node))

    aliases = _expand_aliases(module, assignments, imported, project_aliases, sources)
    return _ModuleBindings(defined - aliases, imported | aliases, sources)


def _expand_aliases(
    module: str,
    assignments: list[tuple[str, str, str]],
    imported: set[str],
    project_aliases: dict[str, str],
    sources: dict[str, tuple[str, str]],
) -> set[str]:
    aliases: set[str] = set()
    while True:
        before = len(aliases) + len(project_aliases)
        for local, root, tail in assignments:
            if root in project_aliases:
                path = project_aliases[root] + (f".{tail}" if tail else "")
                project_aliases.setdefault(local, path)
                sources[local] = _symbol_path(path)
            elif not tail and (root in imported or root in aliases):
                sources[local] = (module, root)
            else:
                continue
            aliases.add(local)
        if len(aliases) + len(project_aliases) == before:
            return aliases


def _symbol_path(path: str) -> tuple[str, str]:
    module, _, name = path.rpartition(".")
    return module, name
