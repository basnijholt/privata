"""Explicit re-exports, allowlist drift, and indirect imports in production."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple

from privata._all import all_declaration
from privata._bindings import import_bindings, module_bindings, module_prefixes, module_scope
from privata._exports import has_module_getattr
from privata._imports import resolve_import_source
from privata._models import IndirectSymbolImport, ReexportIssue
from privata._module_reads import module_attribute_reads

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from privata._config import PrivataConfig
    from privata._models import Module, UnparsableModule

_PYTHON_MODULE_ATTRS = {
    "__all__",
    "__annotations__",
    "__builtins__",
    "__cached__",
    "__dict__",
    "__doc__",
    "__file__",
    "__loader__",
    "__name__",
    "__package__",
    "__path__",
    "__spec__",
}


class _ModuleInterface(NamedTuple):
    defined: set[str]
    imported: set[str]
    sources: dict[str, tuple[str, str]]
    dynamic: bool
    literal_all: frozenset[str] | None
    all_reexports: set[str]
    all_lineno: int
    self_reexports: set[tuple[str, int]]


def _interface(
    module: Module,
    tree: ast.Module,
    known: set[str],
    shadowed_submodules: frozenset[str],
    *,
    strict: bool,
) -> _ModuleInterface:
    bindings = module_bindings(
        tree, module.name, module.package_parts, known, shadowed_submodules=shadowed_submodules
    )
    defined, imported = bindings.defined, bindings.imported
    decl = all_declaration(tree, strict=strict)
    getattr_hook = has_module_getattr(tree)
    names = decl.names or set()
    if getattr_hook:
        defined.update(names - imported)
    explicit = {
        (alias.name, alias.lineno)
        for node in module_scope(tree, runtime_only=True)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias, _, _ in import_bindings(node, module.package_parts)
        if alias.name == alias.asname and alias.lineno not in module.ignored_lines
    }
    return _ModuleInterface(
        defined,
        imported,
        bindings.sources,
        getattr_hook,
        None if decl.names is None else frozenset(decl.names),
        (names if "*" in imported else names & imported) - defined,
        decl.lineno,
        explicit,
    )


def _shadowed_submodules(
    modules: dict[str, Module],
    trees: dict[str, ast.Module],
    known: set[str],
    prefixes: set[str],
) -> frozenset[str]:
    """Find child module names shadowed by runtime bindings in their parent."""
    parents = {
        name: module_bindings(trees[name], name, modules[name].package_parts, known)
        for name in prefixes & trees.keys()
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


def collect_reexport_findings(  # noqa: PLR0913
    project_root: Path,
    modules: dict[str, Module],
    unparsable: list[UnparsableModule],
    config: PrivataConfig,
    generated_paths: set[Path],
    *,
    require_all: bool,
) -> tuple[list[ReexportIssue], list[IndirectSymbolImport]]:
    """Check explicit re-exports and trace production imports to their definitions."""
    prefixes = module_prefixes(modules)
    known = modules.keys() | prefixes
    trees = {name: module.tree for name, module in modules.items() if module.tree is not None}
    shadowed_submodules = _shadowed_submodules(modules, trees, known, prefixes)
    interfaces = {
        name: _interface(modules[name], tree, known, shadowed_submodules, strict=require_all)
        for name, tree in trees.items()
    }
    config_path = project_root / "pyproject.toml"
    allowlists = config.allow_reexports
    issues = [
        ReexportIssue(name, config_path, "", "unknown_allowlist_module", 0)
        for name in allowlists.keys() - modules.keys() - {module.module for module in unparsable}
    ]
    for name, interface in interfaces.items():
        module = modules[name]
        if module.path in generated_paths:
            continue
        allow = allowlists.get(name)
        effective = interface.all_reexports | {symbol for symbol, _ in interface.self_reexports}
        if allow == frozenset() or (allow == "*" and not effective):
            issues.append(ReexportIssue(name, config_path, "", "stale_allowlist_module", 0))
        if allow == "*":
            continue
        allowed = allow or frozenset()
        issues.extend(
            ReexportIssue(name, config_path, symbol, "stale_allowlist", 0)
            for symbol in allowed - effective
        )
        issues.extend(
            ReexportIssue(name, module.path, symbol, "all_reexport", interface.all_lineno)
            for symbol in interface.all_reexports - allowed
        )
        issues.extend(
            ReexportIssue(name, module.path, symbol, "self_reexport", lineno)
            for symbol, lineno in interface.self_reexports
            if symbol not in allowed
        )
    issues.sort(key=lambda item: (str(item.path), item.lineno, item.module, item.kind, item.name))
    return issues, _collect_indirect_symbol_imports(
        modules, trees, interfaces, known, shadowed_submodules
    )


def _symbol_reads(
    consumer: Module,
    tree: ast.Module,
    known: set[str],
    interfaces: dict[str, _ModuleInterface],
    shadowed_submodules: frozenset[str],
) -> Iterator[tuple[str, str, int]]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        source = resolve_import_source(consumer.package_parts, node.level, node.module)
        if source is None or source not in interfaces:
            continue
        literal = interfaces[source].literal_all or ()
        for alias in node.names:
            names = literal if alias.name == "*" else (alias.name,)
            yield from ((source, name, alias.lineno) for name in names)
    for attribute, source in module_attribute_reads(
        tree, consumer.package_parts, known, shadowed_submodules=shadowed_submodules
    ):
        yield source, attribute.attr, attribute.lineno


def _collect_indirect_symbol_imports(
    modules: dict[str, Module],
    trees: dict[str, ast.Module],
    interfaces: dict[str, _ModuleInterface],
    known: set[str],
    shadowed_submodules: frozenset[str],
) -> list[IndirectSymbolImport]:
    findings: list[IndirectSymbolImport] = []
    for consumer_name, tree in trees.items():
        consumer = modules[consumer_name]
        reads = _symbol_reads(consumer, tree, known, interfaces, shadowed_submodules)
        for target, name, lineno in set(reads):
            if target not in interfaces or lineno in consumer.ignored_lines:
                continue
            interface = interfaces[target]
            # A package can publish a symbol under the name of one of its
            # submodules; only a binding to the module itself is exempt.
            submodule = f"{target}.{name}" in known and (
                name not in interface.imported or interface.sources.get(name) == (target, name)
            )
            if (
                name in _PYTHON_MODULE_ATTRS
                or name in interface.defined
                or submodule
                or (interface.dynamic and name not in interface.imported)
            ):
                continue
            findings.append(
                IndirectSymbolImport(
                    target,
                    name,
                    modules[target].path,
                    consumer.name,
                    consumer.path,
                    lineno,
                    _defining_module(interfaces, target, name),
                )
            )
    return sorted(
        findings, key=lambda item: (str(item.imported_by_path), item.lineno, item.module, item.name)
    )


def _defining_module(interfaces: dict[str, _ModuleInterface], target: str, name: str) -> str | None:
    current = (target, name)
    visited = {current}
    while source := interfaces[current[0]].sources.get(current[1]):
        origin, symbol = source
        if source in visited or origin not in interfaces:
            break
        if origin != target and symbol in interfaces[origin].defined:
            return origin
        visited.add(source)
        current = source
    return None
