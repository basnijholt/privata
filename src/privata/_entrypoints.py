"""External public-interface discovery."""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING

from privata._all import all_declaration
from privata._bindings import module_bindings, module_prefixes
from privata._exports import has_module_getattr
from privata._models import TachInterfaceIssue

if sys.version_info >= (3, 11):  # pragma: no cover
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

if TYPE_CHECKING:
    import ast
    from collections.abc import Iterator
    from pathlib import Path

    from privata._models import Module, UnparsableModule

_ENTRYPOINT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_\\.]*:[A-Za-z_][A-Za-z0-9_]*$")
_LITERAL_DOTTED_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
_UVICORN_RE = re.compile(r"\buvicorn\s+([A-Za-z_][A-Za-z0-9_\.]*):([A-Za-z_][A-Za-z0-9_]*)\b")


def collect_external_entrypoints(project_root: Path) -> set[tuple[str, str]]:
    """Return symbols made public by external entrypoint declarations."""
    pairs = _load_pyproject_entrypoints(project_root)
    pairs.update(_load_shell_uvicorn_entrypoints(project_root))
    return pairs


def _load_pyproject_entrypoints(project_root: Path) -> set[tuple[str, str]]:
    """Return pyproject console and GUI script entrypoint targets."""
    pyproject_path = project_root / "pyproject.toml"
    if not pyproject_path.exists():
        return set()

    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project_table = data.get("project", {})

    pairs: set[tuple[str, str]] = set()
    for table_key in ("scripts", "gui-scripts"):
        table = project_table.get(table_key, {})
        if not isinstance(table, dict):
            continue
        for raw in table.values():
            if not isinstance(raw, str):
                continue
            if not _ENTRYPOINT_RE.fullmatch(raw):
                continue
            module_name, symbol_name = raw.split(":", 1)
            pairs.add((module_name, symbol_name))
    return pairs


def _entrypoint_shell_files(project_root: Path) -> list[Path]:
    """Return shell-like files that may launch Python entrypoints."""
    files: list[Path] = []
    files.extend(project_root.glob("*.sh"))
    files.extend(project_root.glob("Dockerfile*"))
    scripts_dir = project_root / "scripts"
    if scripts_dir.exists():
        files.extend(scripts_dir.rglob("*.sh"))
    return sorted(set(files))


def _load_shell_uvicorn_entrypoints(project_root: Path) -> set[tuple[str, str]]:
    """Return Uvicorn app targets referenced by shell files."""
    pairs: set[tuple[str, str]] = set()
    for path in _entrypoint_shell_files(project_root):
        text = path.read_text(encoding="utf-8")
        for module_name, symbol_name in _UVICORN_RE.findall(text):
            pairs.add((module_name, symbol_name))
    return pairs


def _literal_interfaces(path: Path) -> Iterator[tuple[str, list[str]]]:
    if not path.exists():
        return
    interfaces = tomllib.loads(path.read_text(encoding="utf-8")).get("interfaces", [])
    if not isinstance(interfaces, list):
        return
    for interface in interfaces:
        if not isinstance(interface, dict):
            continue
        sources = interface.get("from", [])
        exposed = interface.get("expose", [])
        if not isinstance(sources, list) or not isinstance(exposed, list):
            continue
        names = [name for name in exposed if _is_literal_name(name)]
        for source in sources:
            if _is_literal_name(source):
                yield source, names


def _is_literal_name(raw: object) -> bool:
    return isinstance(raw, str) and _LITERAL_DOTTED_NAME_RE.fullmatch(raw) is not None


def _interface_symbol(source: str, exposed: str) -> tuple[str, str]:
    parent, dot, symbol = exposed.rpartition(".")
    return source + dot + parent, symbol


def load_tach_interface_exports(project_root: Path) -> set[tuple[str, str]]:
    """Return literal symbol exports, resolving dotted names relative to the interface."""
    return {
        _interface_symbol(source, name)
        for source, names in _literal_interfaces(project_root / "tach.toml")
        for name in names
    }


def collect_tach_interface_issues(  # noqa: C901
    project_root: Path, modules: dict[str, Module], unparsable_modules: list[UnparsableModule]
) -> list[TachInterfaceIssue]:
    """Find literal interface modules and symbols that no longer exist."""
    path = project_root / "tach.toml"
    if not path.exists():
        return []
    known = modules.keys() | module_prefixes(modules)
    unparsable = {item.module for item in unparsable_modules}
    missing: set[tuple[str, str, str]] = set()
    # None means a star import or a dynamic hook can supply any name.
    exports: dict[str, set[str] | None] = {}
    for source, names in _literal_interfaces(path):
        if source in unparsable:
            continue
        if source not in known:
            missing.add(("missing_module", source, ""))
            continue
        for exposed in names:
            if f"{source}.{exposed}" in known or f"{source}.{exposed}" in unparsable:
                continue
            target, name = _interface_symbol(source, exposed)
            if target in unparsable:
                continue
            if target not in modules:
                missing.add(("missing_module", target, ""))
                continue
            if target not in exports:
                module = modules[target]
                exports[target] = (
                    _tach_bindings(module, module.tree, known) if module.tree else None
                )
            bound = exports[target]
            if bound is not None and name not in bound:
                missing.add(("missing_symbol", target, name))
    return [TachInterfaceIssue(module, name, path, kind) for kind, module, name in sorted(missing)]


def _tach_bindings(module: Module, tree: ast.Module, known: set[str]) -> set[str] | None:
    defined, imported, _ = module_bindings(tree, module.name, module.package_parts, known)
    if "*" in imported:
        return None
    if not has_module_getattr(tree):
        return defined | imported
    literal = all_declaration(tree).names
    return None if literal is None else defined | imported | literal
