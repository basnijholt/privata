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


class PrivataConfigError(ValueError):
    """Invalid Privata project configuration."""


@dataclass(frozen=True)
class PrivataConfig:
    """Validated exceptions to the no-reexports rule."""

    allow_reexports: dict[str, frozenset[str] | Literal["*"]]


def load_config(project_root: Path) -> PrivataConfig:
    """Load and validate the optional [tool.privata] table."""
    path = project_root / "pyproject.toml"
    if not path.exists():
        return PrivataConfig({})
    text = path.read_text(encoding="utf-8")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        msg = f"invalid pyproject.toml: {error}"
        raise PrivataConfigError(msg) from error
    tool = data.get("tool")
    table = tool.get("privata", {}) if isinstance(tool, dict) else {}
    if not isinstance(table, dict):
        msg = "[tool.privata] must be a table"
        raise PrivataConfigError(msg)
    if unknown := table.keys() - {"allow-reexports"}:
        keys = ", ".join(sorted(unknown))
        msg = f"[tool.privata] unknown keys: {keys}; supported: allow-reexports"
        raise PrivataConfigError(msg)
    raw = table.get("allow-reexports", {})
    if not isinstance(raw, dict):
        msg = "[tool.privata.allow-reexports] must be a table"
        raise PrivataConfigError(msg)
    return PrivataConfig(_parse_allow_reexports(raw))


def _parse_allow_reexports(raw: dict[str, object]) -> dict[str, frozenset[str] | Literal["*"]]:
    allow: dict[str, frozenset[str] | Literal["*"]] = {}
    for module, value in raw.items():
        if not is_dotted_identifier(module):
            msg = f"[tool.privata.allow-reexports] invalid module name: {module!r}"
            raise PrivataConfigError(msg)
        if value == "*":
            allow[module] = "*"
            continue
        if isinstance(value, list):
            names = [name for name in value if isinstance(name, str) and name]
            if len(names) == len(value):
                allow[module] = frozenset(names)
                continue
        msg = f"[tool.privata.allow-reexports] {module!r} must be '*' or a list of non-empty names"
        raise PrivataConfigError(msg)
    return allow
