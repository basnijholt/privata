"""Attribute reads whose receiver resolves to an imported project module."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from privata._bindings import bound_name, import_bindings, module_scope
from privata._modules import dotted_name

if TYPE_CHECKING:
    from collections.abc import Iterable


def module_attribute_reads(
    tree: ast.Module, package: tuple[str, ...], known: set[str]
) -> list[tuple[ast.Attribute, str]]:
    """Resolve module receivers in their lexical scopes, not across a flat import map."""
    visitor = _ModuleReads(package, known)
    visitor.visit(tree)
    # Function bodies can see enclosing imports made after the function was defined.
    for node, closure in visitor.deferred:
        body = [node.body] if isinstance(node, ast.Lambda) else node.body
        visitor.visit_scope(body, closure, args=node.args)
    return visitor.reads


class _ModuleReads(ast.NodeVisitor):
    def __init__(self, package: tuple[str, ...], known: set[str]) -> None:
        self._package = package
        self._known = known
        self._globals: dict[str, str | None] = {}
        self._current = self._closure = self._globals
        self.deferred: list[
            tuple[ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, dict[str, str | None]]
        ] = []
        self.reads: list[tuple[ast.Attribute, str]] = []

    def visit_scope(
        self,
        body: Iterable[ast.AST],
        closure: dict[str, str | None],
        *,
        args: ast.arguments | None = None,
        class_body: bool = False,
        comp_targets: Iterable[ast.expr] = (),
    ) -> None:
        previous = self._current, self._closure
        self._current = closure.copy()
        self._closure = closure if class_body else self._current
        if class_body or args is not None:
            local, globals_ = _scope_names(body)
            if class_body:
                # Until assigned, class-local names fall back to globals, not closure cells.
                globals_ |= local
            else:
                self._current.update(dict.fromkeys(local))
            self._current.update((name, self._globals.get(name)) for name in globals_)
        if args is not None:
            params = (node.arg for node in ast.iter_child_nodes(args) if isinstance(node, ast.arg))
            self._current.update(dict.fromkeys(params))
        self._current.update(
            dict.fromkeys(
                name
                for target in comp_targets
                for node in ast.walk(target)
                if (name := bound_name(node))
            )
        )
        for node in body:
            self.visit(node)
        self._current, self._closure = previous

    def _resolve(self, node: ast.expr) -> str | None:
        path = dotted_name(node)
        if path is None:
            return None
        head, dot, tail = path.partition(".")
        root = self._current.get(head)
        return root + dot + tail if root is not None else None

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (
            isinstance(node.ctx, ast.Load)
            and (source := self._resolve(node.value)) is not None
            and source in self._known
        ):
            self.reads.append((node, source))
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import | ast.ImportFrom) -> None:
        self._current.update(
            (local, path) for _, local, path in import_bindings(node, self._package)
        )

    visit_ImportFrom = visit_Import  # noqa: N815

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Store):
            self._current[node.id] = None
        elif isinstance(node.ctx, ast.Del):
            self._delete(node.id)

    def _delete(self, name: str) -> None:
        class_body = self._closure is not self._current
        self._current[name] = self._globals.get(name) if class_body else None

    def _assign(self, targets: Iterable[ast.expr], value: ast.expr) -> None:
        self.visit(value)
        path = self._resolve(value)
        for target in targets:
            self.visit(target)
            if isinstance(target, ast.Name):
                self._current[target.id] = path

    def visit_Assign(self, node: ast.Assign) -> None:
        self._assign(node.targets, node.value)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._assign((node.target,), node.value)
        elif not isinstance(node.target, ast.Name):
            self.visit(node.target)
        self.visit(node.annotation)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.visit(node.value)
        self.visit(node.target)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self._assign((node.target,), node.value)

    def visit_For(self, node: ast.For | ast.AsyncFor) -> None:
        for child in (node.iter, node.target, *node.body, *node.orelse):
            self.visit(child)

    visit_AsyncFor = visit_For  # noqa: N815

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.type is not None:
            self.visit(node.type)
        if node.name is not None:
            self._current[node.name] = None
        for child in node.body:
            self.visit(child)
        if node.name is not None:
            self._delete(node.name)

    def visit_MatchAs(self, node: ast.MatchAs | ast.MatchStar | ast.MatchMapping) -> None:
        self.generic_visit(node)
        if name := bound_name(node):
            self._current[name] = None

    visit_MatchStar = visit_MatchMapping = visit_MatchAs  # noqa: N815

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> None:
        if isinstance(node, ast.Lambda):
            self.visit(node.args)
        else:
            self._visit_header(node)
            self._current[node.name] = None
        self.deferred.append((node, self._closure))

    visit_AsyncFunctionDef = visit_Lambda = visit_FunctionDef  # noqa: N815

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_header(node)
        self.visit_scope(node.body, self._closure, class_body=True)
        self._current[node.name] = None

    def _visit_header(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        for field, value in ast.iter_fields(node):
            if field != "body":
                for child in value if isinstance(value, list) else [value]:
                    if isinstance(child, ast.AST):
                        self.visit(child)

    def visit_ListComp(
        self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
    ) -> None:
        first, *rest = node.generators
        self.visit(first.iter)
        expressions = (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
        self.visit_scope(
            (first.target, *first.ifs, *rest, *expressions),
            self._closure,
            comp_targets=(gen.target for gen in node.generators),
        )

    def visit_comprehension(self, node: ast.comprehension) -> None:
        for child in (node.iter, node.target, *node.ifs):
            self.visit(child)

    visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_ListComp  # noqa: N815


def _scope_names(body: Iterable[ast.AST]) -> tuple[set[str], set[str]]:
    local: set[str] = set()
    globals_: set[str] = set()
    nonlocals: set[str] = set()
    for item in body:
        for node in module_scope(item):
            if name := bound_name(node):
                local.add(name)
            elif isinstance(node, ast.Global):
                globals_.update(node.names)
            elif isinstance(node, ast.Nonlocal):
                nonlocals.update(node.names)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                local.update(name for _, name, _ in import_bindings(node, ()) if name != "*")
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Del):
                local.add(node.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                local.add(node.target.id)
    return local - globals_ - nonlocals, globals_
