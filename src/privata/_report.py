"""Console formatting for privacy findings."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from privata._models import (
        ExportIssue,
        IndirectSymbolImport,
        Method,
        ModuleCollision,
        PrivateModuleImport,
        PrivateSymbolImport,
        ReexportIssue,
        Symbol,
        TachInterfaceIssue,
        UnparsableModule,
    )


_METHOD_LIST_INDENT = " " * 6
# Keeps the indented method list inside the project's 100-column limit.
_METHOD_LIST_WIDTH = 100 - len(_METHOD_LIST_INDENT)


def print_unparsable_modules(
    unparsable: list[UnparsableModule],
    project_root: Path,
) -> None:
    print(
        f"Found {_count(len(unparsable), 'source file')} that could not be parsed; "
        "skipped files stop contributing references, so every finding below "
        "may be wrong:\n",
    )
    for module in unparsable:
        rel = module.path.relative_to(project_root).as_posix()
        print(f"  {rel}:{module.lineno}: {module.message}")


def print_module_collisions(collisions: list[ModuleCollision], project_root: Path) -> None:
    print(
        f"Found {_count(len(collisions), 'module name')} defined by multiple files; "
        "only one file per name is scanned, so findings for these modules "
        "may be incomplete:\n",
    )
    for collision in collisions:
        rels = ", ".join(path.relative_to(project_root).as_posix() for path in collision.paths)
        print(f"  module `{collision.module}` is defined by: {rels}")


def print_private_candidates(candidates: list[Symbol], project_root: Path) -> None:
    print(f"Found {_count(len(candidates), 'public symbol')} that could be made private:\n")
    for symbol in candidates:
        rel = symbol.path.relative_to(project_root).as_posix()
        print(f"  {rel}:{symbol.lineno}: {symbol.kind} `{symbol.name}`")


def print_method_candidates(methods: list[Method], project_root: Path) -> None:
    """Print method findings grouped by the class that owns them.

    A flat list reads as one decision per method, which is misleading. Ten
    findings in a ten-method class is a single question about the class; the
    ``n of m`` count is what tells those apart, so it leads each group.
    """
    groups: dict[tuple[Path, int, str], list[Method]] = {}
    for method in methods:
        key = (method.path, method.class_lineno, method.class_name)
        groups.setdefault(key, []).append(method)

    print(
        f"Found {_count(len(methods), 'public method')} "
        f"in {_count(len(groups), 'class', 'classes')} that could be made private:\n",
    )
    for (path, class_lineno, class_name), found in groups.items():
        rel = path.relative_to(project_root).as_posix()
        total = found[0].class_public_methods
        print(
            f"  {rel}:{class_lineno}: class `{class_name}` "
            f"({len(found)} of {total} public methods)",
        )
        names = ", ".join(f"{method.name}:{method.lineno}" for method in found)
        for line in textwrap.wrap(names, width=_METHOD_LIST_WIDTH, break_long_words=False):
            print(f"{_METHOD_LIST_INDENT}{line}")


def _count(number: int, singular: str, plural: str | None = None) -> str:
    """Return ``number`` with a correctly pluralised noun."""
    if number == 1:
        return f"1 {singular}"
    return f"{number} {plural if plural is not None else singular + 's'}"


def print_private_module_imports(
    private_module_imports: list[PrivateModuleImport],
    project_root: Path,
) -> None:
    print(
        "Found "
        f"{_count(len(private_module_imports), 'private module import')} "
        "outside the owning package subtree:\n",
    )
    for private_import in private_module_imports:
        rel = private_import.imported_by_path.relative_to(project_root).as_posix()
        print(f"  {rel}:{private_import.lineno}: imports private module `{private_import.module}`")


def print_private_symbol_imports(
    private_symbol_imports: list[PrivateSymbolImport],
    project_root: Path,
) -> None:
    print(
        f"Found {_count(len(private_symbol_imports), 'private symbol import')} "
        "from production modules:\n",
    )
    for private_import in private_symbol_imports:
        rel = private_import.imported_by_path.relative_to(project_root).as_posix()
        print(
            f"  {rel}:{private_import.lineno}: imports private symbol "
            f"`{private_import.module}.{private_import.name}`",
        )


def print_export_issues(export_issues: list[ExportIssue], project_root: Path) -> None:
    print(f"Found {_count(len(export_issues), '__all__ export issue')}:\n")
    for export_issue in export_issues:
        rel = export_issue.path.relative_to(project_root).as_posix()
        if export_issue.kind == "unknown":
            print(
                f"  {rel}:{export_issue.lineno}: "
                f"__all__ exports unknown name `{export_issue.name}`",
            )
        elif export_issue.kind == "private":
            print(
                f"  {rel}:{export_issue.lineno}: "
                f"__all__ exports private name `{export_issue.name}`",
            )
        elif export_issue.kind == "missing_all":
            print(f"  {rel}:{export_issue.lineno}: module is missing a literal __all__ declaration")
        elif export_issue.kind == "non_literal_all":
            print(
                f"  {rel}:{export_issue.lineno}: "
                "__all__ must be assigned once, unconditionally, "
                "as a literal list or tuple of strings",
            )
        else:
            print(
                f"  {rel}:{export_issue.lineno}: "
                f"public name `{export_issue.name}` missing from __all__",
            )


def print_reexport_issues(issues: list[ReexportIssue], project_root: Path) -> None:
    print(f"Found {_count(len(issues), 're-export issue')}:\n")
    for issue in issues:
        rel = issue.path.relative_to(project_root).as_posix()
        symbol = f"`{issue.module}.{issue.name}`"
        match issue.kind:
            case "all_reexport":
                message = f"__all__ re-exports {symbol}"
            case "self_reexport":
                message = f"explicitly re-exports {symbol} with 'as'"
            case "stale_allowlist":
                message = f"allow-reexports entry {symbol} is not re-exported"
            case "stale_allowlist_module":
                message = f"allow-reexports entry for `{issue.module}` allows no active re-exports"
            case _:
                message = f"allow-reexports entry references unknown module `{issue.module}`"
        location = f"{rel}:{issue.lineno}" if issue.lineno else rel
        print(f"  {location}: {message}")


def print_indirect_symbol_imports(issues: list[IndirectSymbolImport], project_root: Path) -> None:
    print(f"Found {_count(len(issues), 'indirect symbol import')}:\n")
    for issue in issues:
        rel = issue.imported_by_path.relative_to(project_root).as_posix()
        hint = f"; import from `{issue.defined_in}` instead" if issue.defined_in else ""
        print(f"  {rel}:{issue.lineno}: accesses `{issue.module}.{issue.name}` indirectly{hint}")


def print_tach_interface_issues(issues: list[TachInterfaceIssue], project_root: Path) -> None:
    count = _count(len(issues), "stale Tach interface entry", "stale Tach interface entries")
    print(f"Found {count}:\n")
    for issue in issues:
        rel = issue.path.relative_to(project_root).as_posix()
        missing = (
            f"missing module `{issue.module}`"
            if issue.kind == "missing_module"
            else f"missing symbol `{issue.module}.{issue.name}`"
        )
        print(f"  {rel}: interface references {missing}")
