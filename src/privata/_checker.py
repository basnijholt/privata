"""Detect module privacy issues within Python source roots."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from privata._config import load_config
from privata._entrypoints import (
    collect_external_entrypoints,
    collect_tach_interface_issues,
    load_tach_interface_exports,
)
from privata._exports import collect_export_issues
from privata._imports import (
    collect_private_module_imports,
    collect_private_symbol_imports,
    find_cross_imports,
)
from privata._methods import (
    collect_method_candidates,
    collect_reexports,
    referenced_names_by_module,
)
from privata._modules import (
    collect_module_collisions,
    collect_modules_with_errors,
    collect_test_consumers,
)
from privata._reexports import collect_reexport_findings
from privata._report import (
    print_export_issues,
    print_indirect_symbol_imports,
    print_method_candidates,
    print_module_collisions,
    print_private_candidates,
    print_private_module_imports,
    print_private_symbol_imports,
    print_reexport_issues,
    print_tach_interface_issues,
    print_unparsable_modules,
)
from privata._signatures import collect_signature_reachable
from privata._source_roots import generated_version_files, is_test_source_root, source_roots

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from privata._models import (
        ExportIssue,
        IndirectSymbolImport,
        Method,
        Module,
        ModuleCollision,
        PrivateModuleImport,
        PrivateSymbolImport,
        ReexportIssue,
        Symbol,
        TachInterfaceIssue,
        UnparsableModule,
    )


class _PrivacyFindings(NamedTuple):
    """All findings produced by one scan of a project."""

    unparsable_modules: list[UnparsableModule]
    candidates: list[Symbol]
    method_candidates: list[Method]
    private_module_imports: list[PrivateModuleImport]
    private_symbol_imports: list[PrivateSymbolImport]
    export_issues: list[ExportIssue]
    module_collisions: list[ModuleCollision]
    reexport_issues: list[ReexportIssue]
    indirect_symbol_imports: list[IndirectSymbolImport]
    tach_interface_issues: list[TachInterfaceIssue]


def _test_helper_cross_imports(
    test_roots: list[Path],
    modules: dict[str, Module],
    test_consumers: dict[str, Module],
) -> set[tuple[str, str]]:
    """Return helper-module symbols in test source roots that co-located test files use.

    Each pass is scoped to a single test root so that test files can only certify
    helper modules in their own root, never production symbols.
    """
    used: set[tuple[str, str]] = set()
    for root in test_roots:
        helpers = {
            name: module for name, module in modules.items() if module.path.is_relative_to(root)
        }
        consumers = {
            name: module
            for name, module in test_consumers.items()
            if module.path.is_relative_to(root)
        }
        used |= find_cross_imports(helpers, consumers)
    return used


def _test_helper_method_references(
    test_roots: list[Path],
    modules: dict[str, Module],
    test_consumers: dict[str, Module],
) -> dict[str, set[str]]:
    """Return names that co-located test files mention, per helper module.

    Helper modules in a test source root exist to serve their own test files, so
    a method those tests call is treated as used.
    """
    references: dict[str, set[str]] = {}
    for root in test_roots:
        helpers = {
            name: module for name, module in modules.items() if module.path.is_relative_to(root)
        }
        consumers = {
            name: module
            for name, module in test_consumers.items()
            if module.path.is_relative_to(root)
        }
        for consumer in consumers.values():
            for module_name, names in referenced_names_by_module(consumer, helpers).items():
                references.setdefault(module_name, set()).update(names)
    return references


def _collect_privacy_findings(
    project_root: Path,
    *,
    include_methods: bool,
    require_all: bool = False,
    no_reexports: bool = False,
) -> _PrivacyFindings:
    """Collect public-symbol and private-module boundary findings.

    ``include_methods`` is required rather than defaulted: the method scan is
    the most expensive part of a run, and every caller knows whether it wants
    the answer.
    """
    config = load_config(project_root)
    roots = source_roots(project_root)
    modules, unparsable_modules = collect_modules_with_errors(roots, require_all=require_all)
    generated_files = generated_version_files(project_root)
    generated_paths = {
        module.path
        for module in modules.values()
        if generated_files and module.path.resolve() in generated_files
    }
    test_roots = [root for root in roots if is_test_source_root(root)]
    test_consumers = collect_test_consumers(test_roots)
    cross_imports = find_cross_imports(modules) | _test_helper_cross_imports(
        test_roots,
        modules,
        test_consumers,
    )
    external_entrypoints = collect_external_entrypoints(project_root)
    public_interface_exports = load_tach_interface_exports(project_root)
    used_symbols = cross_imports | external_entrypoints | public_interface_exports
    signature_reachable = collect_signature_reachable(modules, used_symbols=used_symbols)
    candidates = [
        sym
        for mod in modules.values()
        if mod.path not in generated_paths
        for sym in mod.symbols
        if (sym.module, sym.name) not in used_symbols
        and (sym.module, sym.name) not in signature_reachable
    ]
    candidates.sort(key=lambda s: (str(s.path), s.lineno))
    methods: list[Method] = []
    if include_methods:
        methods = collect_method_candidates(
            modules,
            public_interface=(
                external_entrypoints | public_interface_exports | collect_reexports(modules)
            ),
            test_references=_test_helper_method_references(test_roots, modules, test_consumers),
            require_all=require_all,
        )
    reexports, indirect = (
        collect_reexport_findings(
            project_root,
            modules,
            unparsable_modules,
            config,
            generated_paths,
            require_all=require_all,
        )
        if no_reexports
        else ([], [])
    )
    return _PrivacyFindings(
        unparsable_modules=unparsable_modules,
        candidates=candidates,
        method_candidates=[method for method in methods if method.path not in generated_paths],
        private_module_imports=collect_private_module_imports(modules),
        private_symbol_imports=collect_private_symbol_imports(modules),
        export_issues=[
            issue
            for issue in collect_export_issues(modules, require_all=require_all)
            if issue.path not in generated_paths
        ],
        module_collisions=collect_module_collisions(roots),
        reexport_issues=reexports,
        indirect_symbol_imports=indirect,
        tach_interface_issues=collect_tach_interface_issues(
            project_root, modules, unparsable_modules
        ),
    )


def find_unparsable_modules(project_root: Path) -> list[UnparsableModule]:
    """Find production source files that could not be parsed."""
    return _collect_privacy_findings(project_root, include_methods=False).unparsable_modules


def find_private_candidates(project_root: Path, *, require_all: bool = False) -> list[Symbol]:
    """Find symbols that appear module-local and should be private."""
    findings = _collect_privacy_findings(
        project_root, include_methods=False, require_all=require_all
    )
    return findings.candidates


def find_method_candidates(project_root: Path, *, require_all: bool = False) -> list[Method]:
    """Find public methods that only their own module refers to."""
    findings = _collect_privacy_findings(
        project_root, include_methods=True, require_all=require_all
    )
    return findings.method_candidates


def find_private_module_imports(project_root: Path) -> list[PrivateModuleImport]:
    """Find private modules imported from outside their package subtree."""
    return _collect_privacy_findings(project_root, include_methods=False).private_module_imports


def find_private_symbol_imports(project_root: Path) -> list[PrivateSymbolImport]:
    """Find imports and qualified accesses of another production module's private symbols."""
    return _collect_privacy_findings(project_root, include_methods=False).private_symbol_imports


def find_export_issues(project_root: Path, *, require_all: bool = False) -> list[ExportIssue]:
    """Find inaccurate literal __all__ declarations and optionally require them."""
    findings = _collect_privacy_findings(
        project_root, include_methods=False, require_all=require_all
    )
    return findings.export_issues


def find_module_collisions(project_root: Path) -> list[ModuleCollision]:
    """Find module names that resolve to more than one file across source roots."""
    return _collect_privacy_findings(project_root, include_methods=False).module_collisions


def find_reexport_issues(project_root: Path, *, require_all: bool = False) -> list[ReexportIssue]:
    """Find unallowlisted re-exports and stale allow-reexports entries."""
    return _collect_privacy_findings(
        project_root, include_methods=False, require_all=require_all, no_reexports=True
    ).reexport_issues


def find_indirect_symbol_imports(project_root: Path) -> list[IndirectSymbolImport]:
    """Find production imports and reads that bypass a symbol's defining module."""
    return _collect_privacy_findings(
        project_root, include_methods=False, no_reexports=True
    ).indirect_symbol_imports


def find_tach_interface_issues(project_root: Path) -> list[TachInterfaceIssue]:
    """Find stale literal module and symbol names in Tach interfaces."""
    return _collect_privacy_findings(project_root, include_methods=False).tach_interface_issues


def check_project(
    project_root: Path,
    *,
    include_methods: bool = False,
    require_all: bool = False,
    no_reexports: bool = False,
) -> int:
    """Scan project and report module-local public symbols.

    The method check is off by default. Attribute access is dynamic in Python,
    so it cannot see every caller, and on a large codebase it reports far more
    than the other checks. Opt in with ``include_methods`` once the noise is
    worth it for a given project.
    """
    project_root = project_root.resolve()
    findings = _collect_privacy_findings(
        project_root,
        include_methods=include_methods,
        require_all=require_all,
        no_reexports=no_reexports,
    )

    sections: list[tuple[bool, Callable[[], None]]] = [
        (
            bool(findings.unparsable_modules),
            lambda: print_unparsable_modules(findings.unparsable_modules, project_root),
        ),
        (
            bool(findings.module_collisions),
            lambda: print_module_collisions(findings.module_collisions, project_root),
        ),
        (
            bool(findings.candidates),
            lambda: print_private_candidates(findings.candidates, project_root),
        ),
        (
            bool(findings.method_candidates),
            lambda: print_method_candidates(findings.method_candidates, project_root),
        ),
        (
            bool(findings.private_module_imports),
            lambda: print_private_module_imports(findings.private_module_imports, project_root),
        ),
        (
            bool(findings.private_symbol_imports),
            lambda: print_private_symbol_imports(findings.private_symbol_imports, project_root),
        ),
        (
            bool(findings.export_issues),
            lambda: print_export_issues(findings.export_issues, project_root),
        ),
        (
            bool(findings.reexport_issues),
            lambda: print_reexport_issues(findings.reexport_issues, project_root),
        ),
        (
            bool(findings.indirect_symbol_imports),
            lambda: print_indirect_symbol_imports(findings.indirect_symbol_imports, project_root),
        ),
        (
            bool(findings.tach_interface_issues),
            lambda: print_tach_interface_issues(findings.tach_interface_issues, project_root),
        ),
    ]
    printers = [printer for has_findings, printer in sections if has_findings]
    if not printers:
        print("No module privacy issues found.")
        return 0

    for index, printer in enumerate(printers):
        if index:
            print()
        printer()

    return 1
