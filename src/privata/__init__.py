"""Python module privacy checks."""

from privata._checker import (
    find_export_issues,
    find_indirect_symbol_imports,
    find_method_candidates,
    find_module_collisions,
    find_private_candidates,
    find_private_module_imports,
    find_private_symbol_imports,
    find_reexport_issues,
    find_tach_interface_issues,
    find_unparsable_modules,
)
from privata._imports import (
    collect_private_module_imports,
    collect_private_symbol_imports,
    find_cross_imports,
)
from privata._methods import collect_method_candidates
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
from privata._modules import collect_module_collisions, collect_modules

try:
    from privata._version import __version__
except ImportError:  # pragma: no cover - only used from editable trees before hatch-vcs writes it
    __version__ = "0.0.0"

__all__ = [
    "ExportIssue",
    "IndirectSymbolImport",
    "Method",
    "Module",
    "ModuleCollision",
    "PrivateModuleImport",
    "PrivateSymbolImport",
    "ReexportIssue",
    "Symbol",
    "TachInterfaceIssue",
    "UnparsableModule",
    "__version__",
    "collect_method_candidates",
    "collect_module_collisions",
    "collect_modules",
    "collect_private_module_imports",
    "collect_private_symbol_imports",
    "find_cross_imports",
    "find_export_issues",
    "find_indirect_symbol_imports",
    "find_method_candidates",
    "find_module_collisions",
    "find_private_candidates",
    "find_private_module_imports",
    "find_private_symbol_imports",
    "find_reexport_issues",
    "find_tach_interface_issues",
    "find_unparsable_modules",
]
