"""Validation for literal __all__ declarations."""

from __future__ import annotations

import ast

from privata._all import all_declaration
from privata._models import ExportIssue, Module
from privata._modules import names_from_target, type_checking_guard

_IGNORED_PUBLIC_BINDINGS = {"__getattr__", "__dir__", "logger"}


def collect_export_issues(
    modules: dict[str, Module], *, require_all: bool = False
) -> list[ExportIssue]:
    """Return mismatches in literal __all__, optionally requiring a declaration."""
    issues: list[ExportIssue] = []

    for module in modules.values():
        if module.tree is None:
            continue

        decl = all_declaration(module.tree, strict=require_all)
        all_names, lineno = decl.names, decl.lineno
        if all_names is None:
            if require_all and (
                decl.status == "non_literal" or _requires_declaration(module.path.name, module.tree)
            ):
                issues.append(
                    ExportIssue(
                        module=module.name,
                        path=module.path,
                        name="__all__",
                        kind=f"{decl.status}_all",
                        lineno=lineno,
                    ),
                )
            continue

        # PEP 562 allows a module-level __getattr__ to supply otherwise unbound exports.
        private_candidates = all_names
        if not _has_module_getattr(module.tree):
            all_bindings = _all_bindings(module.tree)
            private_candidates = all_names & all_bindings
            issues.extend(
                ExportIssue(
                    module=module.name,
                    path=module.path,
                    name=name,
                    kind="unknown",
                    lineno=lineno,
                )
                for name in sorted(all_names - all_bindings)
            )

        issues.extend(
            ExportIssue(
                module=module.name,
                path=module.path,
                name=name,
                kind="private",
                lineno=lineno,
            )
            for name in sorted(name for name in private_candidates if _is_private(name))
        )

        public_bindings = _public_bindings(module.tree)
        issues.extend(
            ExportIssue(
                module=module.name,
                path=module.path,
                name=name,
                kind="missing",
                lineno=lineno,
            )
            for name in sorted(public_bindings - all_names)
        )

    return sorted(issues, key=lambda item: (str(item.path), item.lineno, item.kind, item.name))


def _requires_declaration(filename: str, tree: ast.Module) -> bool:
    if filename == "__main__.py":
        return False
    body = tree.body[1:] if ast.get_docstring(tree, clean=False) is not None else tree.body
    return any(
        not (isinstance(node, ast.ImportFrom) and node.module == "__future__" and node.level == 0)
        for node in body
    )


def _all_bindings(tree: ast.Module) -> set[str]:
    bindings: set[str] = set()
    _collect_bound_names(tree.body, bindings, public_only=False, include_imports=True)
    return bindings


def _public_bindings(tree: ast.Module) -> set[str]:
    bindings: set[str] = set()
    _collect_bound_names(
        tree.body,
        bindings,
        public_only=True,
        include_imports=False,
    )
    return bindings


def _has_module_getattr(tree: ast.Module) -> bool:
    """Detect a module-level runtime binding, not just an annotation."""
    blocks = [tree.body]
    while blocks:
        for node in blocks.pop():
            if isinstance(node, ast.If):
                guard = type_checking_guard(node.test)
                if guard is not None:
                    blocks.append(node.orelse if guard else node.body)
                continue
            if isinstance(node, ast.AnnAssign) and node.value is None:
                continue
            if hasattr(ast, "TypeAlias") and isinstance(node, ast.TypeAlias):
                continue
            if "__getattr__" in _bound_names(node):
                return True
            blocks.extend(_nested_public_binding_statements(node))
    return False


def _collect_bound_names(
    statements: list[ast.stmt],
    bindings: set[str],
    *,
    public_only: bool,
    include_imports: bool,
) -> None:
    for node in statements:
        if include_imports or not isinstance(node, (ast.Import, ast.ImportFrom)):
            for name in _bound_names(node):
                _add_binding(bindings, name, public_only=public_only)
        for nested_statements in _nested_public_binding_statements(node):
            _collect_bound_names(
                nested_statements,
                bindings,
                public_only=public_only,
                include_imports=include_imports,
            )


def _bound_names(node: ast.stmt) -> list[str]:
    names: list[str] = []
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        names = [node.name]
    elif isinstance(node, ast.Assign):
        names = [
            name
            for target in node.targets
            for name in names_from_target(target)
            if name != "__all__"
        ]
    elif isinstance(node, ast.AnnAssign):
        names = [name for name in names_from_target(node.target) if name != "__all__"]
    elif hasattr(ast, "TypeAlias") and isinstance(node, ast.TypeAlias):
        names = names_from_target(node.name)
    elif isinstance(node, ast.Import):
        names = [alias.asname or alias.name.split(".")[0] for alias in node.names]
    elif isinstance(node, ast.ImportFrom):
        names = _import_from_bound_names(node)
    return names


def _import_from_bound_names(node: ast.ImportFrom) -> list[str]:
    if node.module == "__future__":
        return []
    return [alias.asname or alias.name for alias in node.names if alias.name != "*"]


def _nested_public_binding_statements(node: ast.stmt) -> list[list[ast.stmt]]:
    if not isinstance(node, ast.Try):
        return []
    return [
        node.body,
        node.orelse,
        node.finalbody,
        *(handler.body for handler in node.handlers),
    ]


def _add_binding(bindings: set[str], name: str, *, public_only: bool) -> None:
    if public_only and name in _IGNORED_PUBLIC_BINDINGS:
        return
    if public_only and _is_private(name):
        return
    bindings.add(name)


def _is_private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))
