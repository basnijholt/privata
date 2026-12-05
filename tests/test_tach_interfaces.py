"""Tach interfaces use literal names where Privata can validate them."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from privata import (
    TachInterfaceIssue,
    find_method_candidates,
    find_private_candidates,
    find_tach_interface_issues,
)
from privata.cli import main
from tests.test_reexports import _write

if TYPE_CHECKING:
    from pathlib import Path


def test_dotted_tach_exposes_symbols_and_modules(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tach.toml": """\
source_roots = ["code"]
[[interfaces]]
from = ["pkg.teams"]
expose = ["resume.fn", "resume.Service", "resume", "tools", "tools.report"]
""",
            "code/pkg/teams/resume.py": "def fn(): ...\nclass Service:\n    def run(self): ...\n",
            "code/pkg/teams/tools/report.py": "",
        },
    )
    assert find_tach_interface_issues(tmp_path) == []
    assert find_private_candidates(tmp_path) == []
    assert find_method_candidates(tmp_path) == []


def test_stale_literal_interfaces_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path,
        {
            "tach.toml": """\
[[interfaces]]
from = ["pkg.missing", "pkg", "pkg.broken", "pkg.*", 3, "pkg..invalid"]
expose = ["gone", ".*", "Save.*", "[A-Z].*", 123, "not-valid"]
[[interfaces]]
from = ["pkg", "pkg.missing"]
expose = ["gone", "deleted.action", "broken.action", "broken"]
[[interfaces]]
from = ["pkg.ns"]
expose = ["child", "removed", "typo"]
[[interfaces]]
from = ["pkg.invalid_input"]
expose = "typo"
""",
            "src/pkg/__init__.py": "",
            "src/pkg/broken.py": "def invalid(:\n",
            "src/pkg/ns/child.py": "",
        },
    )
    path = tmp_path / "tach.toml"
    assert find_tach_interface_issues(tmp_path) == [
        TachInterfaceIssue("pkg.deleted", "", path, "missing_module"),
        TachInterfaceIssue("pkg.missing", "", path, "missing_module"),
        TachInterfaceIssue("pkg", "gone", path, "missing_symbol"),
        TachInterfaceIssue("pkg.ns", "removed", path, "missing_symbol"),
        TachInterfaceIssue("pkg.ns", "typo", path, "missing_symbol"),
    ]
    assert main([str(tmp_path)]) == 1
    out, err = capsys.readouterr()
    assert err == ""
    assert out.startswith("Found 1 source file that could not be parsed")
    assert "Found 5 stale Tach interface entries:\n" in out
    assert "tach.toml: interface references missing symbol `pkg.ns.removed`" in out
    assert "tach.toml: interface references missing symbol `pkg.gone`" in out


def test_tach_module_scope_dynamic_and_imported_bindings(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tach.toml": """\
[[interfaces]]
from = ["bindings"]
expose = ["conditional", "loop", "resource", "captured", "err", "assigned", "imported",
          "renamed", "annotation", "nested", "annotations", "comprehension_local"]
[[interfaces]]
from = ["dynamic_star", "dynamic_hook"]
expose = ["Unseen"]
[[interfaces]]
from = ["literal_hook"]
expose = ["Lazy", "NotListed"]
""",
            "src/bindings.py": """\
from __future__ import annotations
from ext import imported
renamed: object = imported
annotation: int
if flag:
    def conditional(): pass
for loop in things: pass
with thing() as resource: pass
match obj:
    case {'name': captured}: pass
try:
    action()
except Exception as err:
    assigned = True
async def _function():
    import nested
_values = [comprehension_local for comprehension_local in things]
""",
            "src/dynamic_star.py": "from ext import *\n",
            "src/dynamic_hook.py": "def __getattr__(name): ...\n",
            "src/literal_hook.py": "def __getattr__(name): ...\n__all__ = ['Lazy']\n",
        },
    )
    assert [(i.module, i.name) for i in find_tach_interface_issues(tmp_path)] == [
        ("bindings", "annotation"),
        ("bindings", "annotations"),
        ("bindings", "comprehension_local"),
        ("bindings", "nested"),
    ]


@pytest.mark.parametrize("setting", ["interfaces = false", "interfaces = [1, 'not a table']"])
def test_malformed_tach_shapes_are_skipped(tmp_path: Path, setting: str) -> None:
    _write(tmp_path, {"tach.toml": setting})
    assert find_tach_interface_issues(tmp_path) == []


def test_tach_checks_unicode_module_and_symbol_names(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tach.toml": """\
[[interfaces]]
from = ["組織", "不存在"]
expose = ["履歴.状態", "履歴.消失", "履歴.状.*"]
""",
            "src/組織/履歴.py": "状態 = 1\n",
        },
    )
    path = tmp_path / "tach.toml"
    assert find_tach_interface_issues(tmp_path) == [
        TachInterfaceIssue("不存在", "", path, "missing_module"),
        TachInterfaceIssue("組織.履歴", "消失", path, "missing_symbol"),
    ]
    assert find_private_candidates(tmp_path) == []


def test_tach_type_only_imports_are_not_runtime_exports(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tach.toml": '[[interfaces]]\nfrom = ["api"]\nexpose = ["Static", "Runtime"]\n',
            "api.py": """\
import typing
if not typing.TYPE_CHECKING:
    from dependency import Runtime
else:
    from dependency import Static
""",
        },
    )
    assert find_tach_interface_issues(tmp_path) == [
        TachInterfaceIssue("api", "Static", tmp_path / "tach.toml", "missing_symbol")
    ]


def test_tach_recognizes_namespaces_with_only_unparsable_children(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tach.toml": """\
[[interfaces]]
from = ["ns.inner"]
expose = ["broken", "broken.fn", "uncertain", "deleted.fn"]
[[interfaces]]
from = ["ns"]
expose = ["inner", "inner.uncertain"]
""",
            "src/ns/inner/broken.py": "def invalid(:\n",
        },
    )
    assert find_tach_interface_issues(tmp_path) == [
        TachInterfaceIssue("ns.inner.deleted", "", tmp_path / "tach.toml", "missing_module"),
    ]


def test_tach_exposes_type_only_local_definitions(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "tach.toml": '[[interfaces]]\nfrom = ["typed"]\nexpose = ["Event"]\n',
            "typed.py": """\
from typing import TYPE_CHECKING, Protocol
if TYPE_CHECKING:
    class Event(Protocol): ...
""",
        },
    )
    assert find_tach_interface_issues(tmp_path) == []
    assert main([str(tmp_path)]) == 0
