"""Explicit re-exports and production reads through facades."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from privata import (
    IndirectSymbolImport,
    ReexportIssue,
    find_indirect_symbol_imports,
    find_reexport_issues,
)
from privata.cli import main

if TYPE_CHECKING:
    from pathlib import Path


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("config", "error"),
    [
        ("[tool]\nprivata = false", "[tool.privata] must be a table"),
        ("[tool.privata]\nz = 1\na = 2", "unknown keys: a, z; supported: allow-reexports"),
        ('[tool.privata]\nallow-reexports = "*"', "[tool.privata.allow-reexports] must be a table"),
        ('"" = "*"', "invalid module name: ''"),
        ('"pkg..api" = "*"', "invalid module name: 'pkg..api'"),
        ('"pkg.bad-name" = "*"', "invalid module name: 'pkg.bad-name'"),
        ('a = "x"', "'a' must be '*' or a list of non-empty names"),
        ("a = true", "'a' must be '*' or a list of non-empty names"),
        ("a = 42", "'a' must be '*' or a list of non-empty names"),
        ('a = ["x", 1]', "'a' must be '*' or a list of non-empty names"),
        ('a = [""]', "'a' must be '*' or a list of non-empty names"),
    ],
)
def test_invalid_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], config: str, error: str
) -> None:
    if not config.startswith("["):
        config = "[tool.privata.allow-reexports]\n" + config
    _write(tmp_path, {"pyproject.toml": config})
    with pytest.raises(ValueError, match=r"allow-reexports|must be a table"):
        find_reexport_issues(tmp_path)
    assert main([str(tmp_path)]) == 2
    out, err = capsys.readouterr()
    assert not out
    assert err.startswith("privata: ")
    assert error in err


def test_reexports_allowlist_generated_and_unparsable(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pyproject.toml": """\
[tool.privata.allow-reexports]
"pkg.api" = ["LocalAlias", "Never"]
"pkg.broken" = "*"
"pkg.empty" = []
"pkg.gone" = "*"
"pkg.ok" = "*"
"pkg.version" = "*"
"pkg.wild" = "*"

[tool.setuptools_scm]
version_file = "src/pkg/version.py"
""",
            "src/pkg/api.py": """\
from __future__ import annotations as annotations
import dependency as dependency
from ext import (
    Approved as Approved,  # privata: ignore
    Renamed as LocalAlias,
    Other as Other,
)
try:
    from opt import Client
except ImportError:
    class Client: pass
if on:
    import one as one
with ctx():
    from ext import With as With
for item in items:
    import two as two
match value:
    case 0:
        import three as three
def _nested():
    import nested as nested
class _Nested:
    import nested as nested
__all__ = ["Client", "LocalAlias", "Other"]
""",
            "src/pkg/broken.py": "def f(:\n",
            "src/pkg/empty.py": "",
            "src/pkg/ok.py": "from opt import Public\n__all__ = ['Public']\n",
            "src/pkg/version.py": "from opt import NotChecked as NotChecked\n",
            "src/pkg/wild.py": "",
        },
    )
    config = tmp_path / "pyproject.toml"
    api = tmp_path / "src/pkg/api.py"
    assert find_reexport_issues(tmp_path) == [
        ReexportIssue("pkg.api", config, "Never", "stale_allowlist", 0),
        ReexportIssue("pkg.empty", config, "", "stale_allowlist_module", 0),
        ReexportIssue("pkg.gone", config, "", "unknown_allowlist_module", 0),
        ReexportIssue("pkg.wild", config, "", "stale_allowlist_module", 0),
        ReexportIssue("pkg.api", api, "dependency", "self_reexport", 2),
        ReexportIssue("pkg.api", api, "Other", "self_reexport", 6),
        ReexportIssue("pkg.api", api, "one", "self_reexport", 13),
        ReexportIssue("pkg.api", api, "With", "self_reexport", 15),
        ReexportIssue("pkg.api", api, "two", "self_reexport", 17),
        ReexportIssue("pkg.api", api, "three", "self_reexport", 20),
        ReexportIssue("pkg.api", api, "Other", "all_reexport", 25),
    ]


def test_alias_fixed_point_and_origin_hints(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "src/ns/defs/impl.py": "Original = 1\n",
            "src/ns/facade.py": """\
from .defs.impl import Original as Direct
from . import defs as namespace
import ns.defs.impl
import ext
import ext as external
Early = Late
Late: int = Again
Again = namespace.impl.Original
Bare = Direct
NS = ns.defs
Qualified = NS.impl.Original
Computed = ns.defs.impl.Original + 1
ThirdParty = external.Name
ExternalAlias = ext
Direct: int
__all__ = ['Early', 'Late', 'Again', 'Bare', 'Qualified', 'NS', 'Computed', 'ThirdParty',
           'Direct', 'ExternalAlias']
""",
            "src/ns/outer.py": "from .facade import Early as Through\n",
            "src/ns/cycle1.py": "from .cycle2 import Loop\n",
            "src/ns/cycle2.py": "from .cycle1 import Loop\n",
            "src/ns/use.py": """\
from .outer import Through
from .facade import Computed, ThirdParty, Direct, Qualified, Bare, ExternalAlias
from .facade import (
    Early,  # privata: ignore
    Late,
)

from .facade import __all__, __name__
from .cycle1 import Loop
from . import defs
from ..missing import unknown
from .defs import impl
import ns.facade
""",
        },
    )
    findings = find_reexport_issues(tmp_path)
    assert {f.name for f in findings} == {
        "Early",
        "Late",
        "Again",
        "Bare",
        "Qualified",
        "NS",
        "Direct",
        "ExternalAlias",
    }
    indirect = find_indirect_symbol_imports(tmp_path)
    assert [(f.module, f.name, f.imported_by, f.lineno, f.defined_in) for f in indirect] == [
        ("ns.cycle2", "Loop", "ns.cycle1", 1, None),
        ("ns.cycle1", "Loop", "ns.cycle2", 1, None),
        ("ns.facade", "Early", "ns.outer", 1, "ns.defs.impl"),
        ("ns.outer", "Through", "ns.use", 1, "ns.defs.impl"),
        ("ns.facade", "Bare", "ns.use", 2, "ns.defs.impl"),
        ("ns.facade", "Direct", "ns.use", 2, "ns.defs.impl"),
        ("ns.facade", "ExternalAlias", "ns.use", 2, None),
        ("ns.facade", "Qualified", "ns.use", 2, "ns.defs.impl"),
        ("ns.facade", "Late", "ns.use", 5, "ns.defs.impl"),
        ("ns.cycle1", "Loop", "ns.use", 9, None),
    ]
    assert indirect[2] == IndirectSymbolImport(
        "ns.facade",
        "Early",
        tmp_path / "src/ns/facade.py",
        "ns.outer",
        tmp_path / "src/ns/outer.py",
        1,
        "ns.defs.impl",
    )


def test_bindings_lazy_exports_and_strict_all(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "src/facade.py": """\
from ext import Present
from ext import *
try:
    from opt import Fallback
except ImportError:
    class Fallback: pass
__all__ = ['Present', 'Star', 'Fallback']
__all__.append('Fallback')
""",
            "src/lazy.py": """\
from ext import Value
__all__ = ['Lazy', 'Value']
def __getattr__(name): ...
""",
            "src/dynamic.py": "from ext import Implicit\ndef __getattr__(name): ...\n",
            "src/annotation.py": "from ext import Imported\nBare: int\nImported: int\n",
            "src/use.py": """\
from facade import Star, Fallback
from lazy import Lazy, Value, Absent
from dynamic import Anything, Implicit
from annotation import Bare, Imported
""",
        },
    )
    assert {(r.module, r.name) for r in find_reexport_issues(tmp_path)} == {
        ("facade", "Present"),
        ("facade", "Star"),
        ("lazy", "Value"),
    }
    assert [(r.module, r.name) for r in find_reexport_issues(tmp_path, require_all=True)] == [
        ("lazy", "Value"),
    ]
    assert [(r.module, r.name) for r in find_indirect_symbol_imports(tmp_path)] == [
        ("facade", "Star"),
        ("lazy", "Value"),
        ("dynamic", "Implicit"),
        ("annotation", "Bare"),
        ("annotation", "Imported"),
    ]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="requires PEP 695 syntax")
def test_type_statement_is_a_definition(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "types_here.py": "from ext import Other\ntype Own = Other\n__all__ = ['Own']\n",
            "use.py": "from types_here import Own\n",
        },
    )
    assert find_reexport_issues(tmp_path) == []
    assert find_indirect_symbol_imports(tmp_path) == []


def test_attribute_reads_use_lexical_scopes(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "src/pkg/api.py": "from ext import Leak\nclass Local: pass\n",
            "src/pkg/use.py": """\
from . import api as f
import pkg.api
import pkg.api as direct
pkg.api.Leak; pkg.api.Leak  # yes
import pkg.api as alias
alias.Leak  # yes
f: int
f.Leak  # yes
f.Leak = 1
f.Leak: int
del f.Leak
f.Leak  # privata: ignore
make().Leak

@f.Leak  # yes
def defaults(f: f.Leak = f.Leak, /, *args, q=f.Leak, **kwargs):  # yes
    return f.Leak

def no_closure_match():
    f.Leak
    match something:
        case first as f: return f.Leak
        case [*f]: return f.Leak
        case {**f}: return f.Leak

def deleted():
    f.Leak
    del f
    f.Leak

def annotation():
    f.Leak
    f: object

def under_exception():
    f.Leak
    try: raise ValueError()
    except f.Leak as f: return f.Leak
    except: pass

def global_read():
    f = object()
    def nested():
        global f
        return f.Leak  # yes

def nonlocal_read():
    from . import api as mod
    def nested():
        nonlocal mod
        return mod.Leak  # yes

def function_from_import():
    from . import api as other
    other.Leak  # yes

def external_shadow():
    from external import f
    f.Leak

def enclosed_class():
    f = object()
    class LocalShadows:
        f = object()
        f.Leak
    class UsesClosure:
        f.Leak

async def local_import(f):
    f.Leak
    from . import api as other
    other.Leak  # yes
    async for item in other.Leak:  # yes
        item.Leak

@f.Leak  # yes
class C(f.Leak):  # yes
    import pkg.api as k
    k.Leak  # yes
    f = object()
    f.Leak
    del f
    f.Leak
    class Inner:
        k.Leak
        f.Leak  # yes
    def method(self, default=k.Leak):  # yes
        return k.Leak
    async def other(self): return f.Leak  # yes
    [k.Leak for v in k.Leak]  # yes
    def no_k(self): return k.Leak

(f.Leak for f in f.Leak)  # yes
[f.Leak for x in () for f in f.Leak]
{v: f.Leak for f, v in stuff}
{f.Leak for f in stuff}
[f.Leak for x in stuff]  # yes
lambda f=f.Leak: f.Leak  # yes
lambda: f.Leak  # yes
for item in direct.Leak:  # yes
    item.Leak
if (local := object()):
    local.Leak
local += f.Leak  # yes

def later(): return later_import.Leak  # yes
from . import api as later_import
""",
            "src/test_uses_facade.py": "from pkg.api import Leak\n",
        },
    )
    lines = (tmp_path / "src/pkg/use.py").read_text(encoding="utf-8").splitlines()
    expected = [n for n, line in enumerate(lines, 1) if "# yes" in line]
    assert [(f.imported_by, f.name, f.lineno) for f in find_indirect_symbol_imports(tmp_path)] == [
        ("pkg.use", "Leak", n) for n in expected
    ]


def test_cli_opt_in_allowlist_and_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        {
            "origin.py": "def A(): ...\n",
            "facade.py": "from origin import A as A\n"
            "from dependency import B as B\n"
            "__all__ = ['A', 'B']\n",
            "consumer.py": "from facade import A, B\n",
        },
    )
    assert main([str(tmp_path)]) == 0
    assert capsys.readouterr().out == "No module privacy issues found.\n"
    _write(
        tmp_path,
        {
            "pyproject.toml": """\
[tool.privata.allow-reexports]
facade = ["A", "Stale"]
missing = "*"
origin = []
"""
        },
    )
    assert main([str(tmp_path), "--no-reexports"]) == 1
    out, err = capsys.readouterr()
    assert err == ""
    assert "Found 5 re-export issues" in out
    assert "pyproject.toml: allow-reexports entry `facade.Stale` is not re-exported" in out
    assert "pyproject.toml: allow-reexports entry references unknown module `missing`" in out
    assert "pyproject.toml: allow-reexports entry for `origin` allows no active re-exports" in out
    assert "facade.py:2: explicitly re-exports `facade.B`" in out
    assert "facade.py:3: __all__ re-exports `facade.B`" in out
    assert "consumer.py:1: accesses `facade.A` indirectly; import from `origin` instead" in out
    assert "consumer.py:1: accesses `facade.B` indirectly\n" in out
    _write(
        tmp_path,
        {
            "pyproject.toml": '[tool.privata.allow-reexports]\nfacade = "*"\n',
            "consumer.py": "from origin import A\n",
        },
    )
    assert main([str(tmp_path), "--no-reexports"]) == 0


@pytest.mark.parametrize("reverse", [False, True])
def test_conditional_arms_do_not_share_receiver_bindings(tmp_path: Path, *, reverse: bool) -> None:
    imported = "    backend.connect()  # indirect\n"
    local = "    backend = NativeBackend()\n    backend.connect()\n"
    first, second = (imported, local) if reverse else (local, imported)
    body = f"import facade as backend\nif condition:\n{first}else:\n{second}backend.connect()\n"
    _write(tmp_path, {"facade.py": "from ext import connect\n", "consumer.py": body})
    assert [f.lineno for f in find_indirect_symbol_imports(tmp_path)] == [
        n for n, line in enumerate(body.splitlines(), 1) if "# indirect" in line
    ]


def test_runtime_bindings_skip_type_only_imports_but_consumers_are_checked(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "facade.py": "from ext import Service\n",
            "lazy.py": """\
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from facade import Service as Service
else:
    from ext import Runtime as Runtime
if not TYPE_CHECKING:
    from ext import Kept as Kept
else:
    from facade import Service as Static
__all__ = ['Service']
def __getattr__(name): ...
""",
            "consumer.py": """\
from typing import TYPE_CHECKING
from lazy import Service, Unlisted
if TYPE_CHECKING:
    import facade
    item: facade.Service
""",
        },
    )
    assert [(f.module, f.name, f.kind) for f in find_reexport_issues(tmp_path)] == [
        ("lazy", "Runtime", "self_reexport"),
        ("lazy", "Kept", "self_reexport"),
    ]
    assert [(f.imported_by, f.module, f.name) for f in find_indirect_symbol_imports(tmp_path)] == [
        ("consumer", "facade", "Service"),
        ("lazy", "facade", "Service"),
        ("lazy", "facade", "Service"),
    ]


@pytest.mark.parametrize(
    "replacement",
    [
        "connect = traced(connect)",
        "connect: object = traced(connect)",
        "connect = dependency.connect",
        "def connect(): ...",
        "class connect: pass",
        "connect += 1",
        "connect, other = (1, 2)",
        pytest.param(
            "type connect = int",
            marks=pytest.mark.skipif(sys.version_info < (3, 12), reason="requires PEP 695 syntax"),
        ),
    ],
)
def test_top_level_definition_replaces_previous_alias_provenance(
    tmp_path: Path, replacement: str
) -> None:
    _write(
        tmp_path,
        {
            "origin.py": "def connect(): ...\n",
            "service.py": f"""\
import origin as _impl
import dependency
connect = _impl.connect
{replacement}
__all__ = ['connect']
""",
            "facade.py": "from service import connect\n",
            "consumer.py": "from service import connect\nfrom facade import connect\n",
        },
    )
    assert find_reexport_issues(tmp_path) == []
    assert [(f.module, f.name, f.defined_in) for f in find_indirect_symbol_imports(tmp_path)] == [
        ("facade", "connect", "service"),
    ]


def test_star_import_expands_literal_all_only(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "pkg/source.py": "class Service: pass\n",
            "pkg/facade.py": """\
from .source import Service
Service = Service
def home(): ...
__all__ = ['Service', 'home']
""",
            "pkg/no_all.py": "from .source import Service\n",
            "pkg/empty_all.py": "from .source import Service\n__all__ = []\n",
            "pkg/consumer.py": """\
from .facade import *
from .facade import *  # privata: ignore
from .no_all import *
from .empty_all import *
""",
        },
    )
    findings = find_indirect_symbol_imports(tmp_path)
    assert [(f.module, f.name, f.lineno, f.defined_in) for f in findings] == [
        ("pkg.facade", "Service", 1, "pkg.source"),
    ]
