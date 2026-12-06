"""Lexical attribute accesses on imported modules."""

from __future__ import annotations

import ast
from collections import defaultdict
from functools import cache
from typing import TYPE_CHECKING

from privata._bindings import bound_name, import_bindings, module_prefixes, project_module_target
from privata._modules import dotted_name

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    _Arms = frozenset[int]
    _Aliases = dict[str, str]
    _Bindings = dict[str, list[tuple[_Arms, str | None]]]
    _ScopeNode = tuple[ast.AST, _Arms, Iterable[ast.AST], set[str]]


def _scope_parts(node: ast.AST) -> tuple[Iterable[ast.AST], Iterable[ast.AST], set[str]]:
    """Separate enclosing-scope syntax, child body, and child parameters."""
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            header = (n for n in ast.iter_child_nodes(node) if not isinstance(n, ast.stmt))
            args = _parameters(node.args) if not isinstance(node, ast.ClassDef) else set()
            return header, node.body, args
        case ast.Lambda(args=args, body=body):
            return (args,), (body,), _parameters(args)
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            first, *rest = node.generators
            result = (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
            return (first.iter,), (first.target, *first.ifs, *rest, *result), set()
        case ast.AnnAssign(target=ast.Name(), value=None, annotation=annotation):
            return (annotation,), (), set()
        case _:
            return ast.iter_child_nodes(node), (), set()


def _parameters(args: ast.arguments) -> set[str]:
    return {arg.arg for arg in ast.iter_child_nodes(args) if isinstance(arg, ast.arg)}


def _scope_nodes(body: Iterable[ast.AST]) -> Iterator[_ScopeNode]:
    stack: list[tuple[ast.AST, _Arms]] = [(node, frozenset()) for node in reversed(tuple(body))]
    while stack:
        node, arms = stack.pop()
        outer, inner, params = _scope_parts(node)
        yield node, arms, inner, params
        if isinstance(node, ast.If):
            # Opposite signs identify mutually exclusive arms of the same If.
            first, second = arms | {id(node)}, arms | {-id(node)}
            stack.extend((child, second) for child in reversed(node.orelse))
            stack.extend((child, first) for child in reversed(node.body))
            stack.append((node.test, arms))
        else:
            stack.extend((child, arms) for child in reversed(tuple(outer)))


def _walrus_names(body: Iterable[ast.AST]) -> Iterator[str]:
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            yield node.target.id
        stack.extend(ast.iter_child_nodes(node))


def _import_facts(
    node: ast.Import | ast.ImportFrom,
    package: tuple[str, ...],
    known: set[str],
    shadowed_submodules: frozenset[str],
) -> Iterator[tuple[str, str | None]]:
    for alias, local, path in import_bindings(node, package):
        yield local, project_module_target(node, path, known, shadowed_submodules)
        if isinstance(node, ast.Import) and shadowed_submodules:
            # Track explicit loads of shadowed children as dotted keys, not local names.
            for loaded in (module_prefixes((alias.name,)) | {alias.name}) & shadowed_submodules:
                yield loaded, loaded


def _bindings(
    nodes: list[_ScopeNode],
    package: tuple[str, ...],
    known: set[str],
    shadowed_submodules: frozenset[str],
    *,
    lexical_locals: bool,
) -> _Bindings:
    bindings: _Bindings = defaultdict(list)
    for node, arms, child, _ in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for local, target in _import_facts(node, package, known, shadowed_submodules):
                bindings[local].append((arms, target))
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Del):
            bindings[node.id].append((arms, None))
        elif lexical_locals and isinstance(node, ast.AnnAssign) and node.value is None:
            if isinstance(node.target, ast.Name):
                bindings[node.target.id].append((arms, None))
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            # Comprehension walruses bind outside the comprehension (PEP 572).
            for walrus_name in _walrus_names(child):
                bindings[walrus_name].append((arms, None))
        elif name := bound_name(node):
            bindings[name].append((arms, None))
    return bindings


def _visible(base: _Aliases, bindings: _Bindings, arms: _Arms, params: set[str]) -> _Aliases:
    opposite = {-arm for arm in arms}
    # A read ignores binding facts from an impossible sibling arm. Outside a
    # conditional, conflicting facts hide the name rather than guessing a path.
    overrides = {
        name: next(iter(paths)) if len(paths) == 1 else None
        for name, options in bindings.items()
        if (paths := {path for branch, path in options if branch.isdisjoint(opposite)})
    }
    return {name: path for name, path in (base | overrides).items() if path and name not in params}


def _module_receiver(
    node: ast.Attribute, aliases: _Aliases, known: set[str], shadowed_submodules: frozenset[str]
) -> str | None:
    root, dot, suffix = (dotted_name(node.value) or "").partition(".")
    if (alias := aliases.get(root)) is None or (target := alias + dot + suffix) not in known:
        return None
    # A loaded child is a module, not the shadowing symbol. Conversely, do not
    # follow a receiver through a shadowed child unless that child was imported.
    if f"{target}.{node.attr}" in aliases:
        return None
    if dot and shadowed_submodules:
        for part in module_prefixes((suffix,)) | {suffix}:
            path = f"{alias}.{part}"
            if path in shadowed_submodules and path not in aliases:
                return None
    return target


def module_attribute_reads(
    tree: ast.Module,
    package: tuple[str, ...],
    known: set[str],
    *,
    shadowed_submodules: frozenset[str] = frozenset(),
    include_writes: bool = False,
) -> Iterator[tuple[ast.Attribute, str]]:
    """Resolve module attribute reads, optionally including stores and deletes."""

    def scan(
        body: Iterable[ast.AST],
        owner: ast.AST,
        params: set[str],
        enclosing: _Aliases,
        module_aliases: _Aliases,
    ) -> Iterator[tuple[ast.Attribute, str]]:
        nodes = list(_scope_nodes(body))
        lexical_locals = not isinstance(owner, (ast.Module, ast.ClassDef))
        bindings = _bindings(
            nodes, package, known, shadowed_submodules, lexical_locals=lexical_locals
        )
        globals_ = {
            name for node, *_ in nodes if isinstance(node, ast.Global) for name in node.names
        }
        nonlocals = {
            name for node, *_ in nodes if isinstance(node, ast.Nonlocal) for name in node.names
        }
        hidden = globals_ | (bindings.keys() - nonlocals if lexical_locals else set())
        base = {name: path for name, path in enclosing.items() if name not in hidden}
        base |= {name: module_aliases[name] for name in globals_ & module_aliases.keys()}

        @cache
        def visible(arms: _Arms) -> _Aliases:
            return _visible(base, bindings, arms, params)

        for node, arms, child, child_params in nodes:
            if (
                isinstance(node, ast.Attribute)
                and (include_writes or isinstance(node.ctx, ast.Load))
                and (target := _module_receiver(node, visible(arms), known, shadowed_submodules))
            ):
                yield node, target
            if child:
                closure = enclosing if isinstance(owner, ast.ClassDef) else visible(arms)
                root_aliases = visible(arms) if isinstance(owner, ast.Module) else module_aliases
                yield from scan(child, node, child_params, closure, root_aliases)

    yield from scan(tree.body, tree, set(), {}, {})
