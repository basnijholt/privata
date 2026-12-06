"""Module-scope bindings and the provenance of imported names."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple

from privata._modules import defined_names, dotted_name, resolve_import_source, type_checking_guard

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from privata._models import Module

_NESTED_SCOPES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


class _ModuleBindings(NamedTuple):
    defined: set[str]
    imported: set[str]
    sources: dict[str, tuple[str, str]]
    runtime_defined: set[str]


def module_prefixes(modules: Iterable[str]) -> set[str]:
    """Find strict dotted prefixes, including namespace packages with no file."""
    return {name[:i] for name in modules for i, char in enumerate(name) if char == "."}


def module_scope(node: ast.AST, *, runtime_only: bool = False) -> Iterator[ast.AST]:
    """Walk bindings in this scope without entering a nested scope's body."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        if isinstance(current, _NESTED_SCOPES):
            continue
        if isinstance(current, ast.AnnAssign) and current.value is None:
            stack.append(current.annotation)
            continue
        if runtime_only and isinstance(current, ast.If):
            guard = type_checking_guard(current.test)
            if guard is not None:
                stack.extend(reversed(current.orelse if guard else current.body))
                continue
        stack.extend(reversed(tuple(ast.iter_child_nodes(current))))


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


def project_module_target(
    node: ast.Import | ast.ImportFrom,
    path: str | None,
    known: set[str],
    shadowed_submodules: frozenset[str],
) -> str | None:
    """Distinguish a module import from a same-named package attribute."""
    if path is None or path not in known:
        return None
    if isinstance(node, ast.ImportFrom) and path in shadowed_submodules:
        return None
    return path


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
    tree: ast.Module,
    module: str,
    package: tuple[str, ...],
    known: set[str],
    *,
    shadowed_submodules: frozenset[str] = frozenset(),
) -> _ModuleBindings:
    """Separate local definitions from imports and aliases to those imports."""
    all_defined: set[str] = set()
    runtime_defined: set[str] = set()
    imported: set[str] = set()
    project_aliases: dict[str, str] = {}
    sources: dict[str, tuple[str, str]] = {}
    assignments: dict[str, list[tuple[str, str]]] = {}
    for statement in tree.body:
        # A direct module statement replaces earlier values; a definition in
        # a conditional block may instead be a fallback for an import.
        for name in _overwritten_names(statement, package):
            runtime_defined.discard(name)
            imported.discard(name)
            project_aliases.pop(name, None)
            sources.pop(name, None)
            assignments.pop(name, None)
        # Local definitions also serve typing-only consumers; only runtime
        # imports and assignments determine re-export provenance.
        all_defined.update(
            definition for node in module_scope(statement) if (definition := bound_name(node))
        )
        for node in module_scope(statement, runtime_only=True):
            if binding := bound_name(node):
                runtime_defined.add(binding)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for _, local, path in import_bindings(node, package):
                    imported.add(local)
                    if path is not None:
                        sources[local] = _symbol_path(path)
                    if target := project_module_target(node, path, known, shadowed_submodules):
                        project_aliases[local] = target
                    else:
                        project_aliases.pop(local, None)
            for local, root, tail in _assignments(node):
                assignments.setdefault(local, []).append((root, tail))

    aliases = _expand_aliases(module, assignments, imported, project_aliases, sources, known)
    bound_imports = imported | aliases
    runtime_defined -= aliases
    defined = runtime_defined | (all_defined - bound_imports)
    return _ModuleBindings(defined, bound_imports, sources, runtime_defined)


def shadowed_submodules(
    modules: dict[str, Module], known: set[str], prefixes: set[str]
) -> frozenset[str]:
    """Find child module names shadowed by runtime bindings in their parent."""
    parents = {
        name: module_bindings(tree, name, modules[name].package_parts, known)
        for name in prefixes & modules.keys()
        if (tree := modules[name].tree) is not None
    }
    shadowed: set[str] = set()
    for path in known:
        parent, _, name = path.rpartition(".")
        if (bindings := parents.get(parent)) and (
            name in bindings.runtime_defined
            or (name in bindings.imported and bindings.sources.get(name) != (parent, name))
        ):
            shadowed.add(path)
    return frozenset(shadowed)


def _overwritten_names(statement: ast.stmt, package: tuple[str, ...]) -> Iterator[str]:
    if isinstance(statement, (ast.Import, ast.ImportFrom)):
        yield from (local for _, local, _ in import_bindings(statement, package))
        return
    if isinstance(statement, ast.AnnAssign) and statement.value is None:
        return
    # A reference to the existing binding can still be a simple alias.
    reads_previous = {local for local, root, _ in _assignments(statement) if local == root}
    targets: tuple[ast.expr, ...]
    if isinstance(statement, ast.AugAssign):
        targets = (statement.target,)
    elif isinstance(statement, ast.Assign):
        targets = tuple(statement.targets)
    else:
        yield from (name for name in defined_names(statement) if name not in reads_previous)
        return
    yield from (
        name
        for target in targets
        for node in ast.walk(target)
        if (name := bound_name(node)) and name not in reads_previous
    )


def _expand_aliases(  # noqa: PLR0913
    module: str,
    assignments: dict[str, list[tuple[str, str]]],
    imported: set[str],
    project_aliases: dict[str, str],
    sources: dict[str, tuple[str, str]],
    known: set[str],
) -> set[str]:
    # A self-assignment of an import is still an alias, but keeps its original source.
    aliases = {
        local for local, edges in assignments.items() if local in imported and (local, "") in edges
    }
    while True:
        before = len(aliases) + len(project_aliases)
        for local, edges in assignments.items():
            for root, tail in edges:
                if local == root and not tail:
                    continue
                if root in project_aliases:
                    path = project_aliases[root] + (f".{tail}" if tail else "")
                    parent, name = _symbol_path(path)
                    if path not in known and parent not in known:
                        continue
                    if path in known:
                        project_aliases.setdefault(local, path)
                    sources[local] = (parent, name)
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
