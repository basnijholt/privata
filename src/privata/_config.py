"""Project configuration for Privata."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from privata._modules import is_dotted_identifier

if sys.version_info >= (3, 11):  # pragma: no cover
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class PrivataConfig:
    """Validated exceptions to the no-reexports rule."""

    allow_reexports: dict[str, frozenset[str] | Literal["*"]]


def load_config(project_root: Path) -> PrivataConfig:
    """Load and validate the optional [tool.privata] table."""
    path = project_root / "pyproject.toml"
    if not path.exists():
        return PrivataConfig({})
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    tool = data.get("tool")
    table = tool.get("privata", {}) if isinstance(tool, dict) else {}
    if not isinstance(table, dict):
        msg = "[tool.privata] must be a table"
        raise ValueError(msg)  # noqa: TRY004 - the CLI treats invalid config as ValueError.
    if unknown := table.keys() - {"allow-reexports"}:
        keys = ", ".join(sorted(unknown))
        msg = f"[tool.privata] unknown keys: {keys}; supported: allow-reexports"
        raise ValueError(msg)
    raw = table.get("allow-reexports", {})
    if not isinstance(raw, dict):
        msg = "[tool.privata.allow-reexports] must be a table"
        raise ValueError(msg)  # noqa: TRY004 - the CLI treats invalid config as ValueError.
    allow: dict[str, frozenset[str] | Literal["*"]] = {}
    for module, value in raw.items():
        if not is_dotted_identifier(module):
            msg = f"[tool.privata.allow-reexports] invalid module name: {module!r}"
            raise ValueError(msg)
        if value == "*":
            allow[module] = "*"
            continue
        if isinstance(value, list):
            names = [name for name in value if isinstance(name, str) and name]
            if len(names) == len(value):
                allow[module] = frozenset(names)
                continue
        msg = f"[tool.privata.allow-reexports] {module!r} must be '*' or a list of non-empty names"
        raise ValueError(msg)
    return PrivataConfig(allow)
