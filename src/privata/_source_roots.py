"""Source-root discovery and source-file filtering."""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING

if sys.version_info >= (3, 11):  # pragma: no cover
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

if TYPE_CHECKING:
    from pathlib import Path

_IGNORED_SOURCE_DIR_NAMES = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "docs",
    "htmlcov",
    "site",
    "tests",
}

_GENERATED_VERSION_FILE_KEYS = (
    ("tool", "hatch", "build", "hooks", "vcs", "version-file"),
    ("tool", "setuptools_scm", "version_file"),
    ("tool", "setuptools_scm", "write_to"),
    ("tool", "versioningit", "write", "file"),
)


_TEST_FILENAME_RE = re.compile(r"(?:test_\w+|\w+_test|test[A-Z]\w*|\w+Test)\.py")


def is_test_module_filename(name: str) -> bool:
    """Return whether a filename matches a recognised test-file naming convention."""
    return bool(_TEST_FILENAME_RE.fullmatch(name))


def _src_dir(project_root: Path) -> Path | None:
    """Return the conventional src/ root when it exists."""
    src = project_root / "src"
    return src if src.is_dir() else None


def _load_tach_source_roots(project_root: Path) -> list[Path]:
    """Load Tach source roots from tach.toml."""
    tach_path = project_root / "tach.toml"
    if not tach_path.exists():
        return []

    data = tomllib.loads(tach_path.read_text(encoding="utf-8"))
    source_roots = data.get("source_roots", [])
    if not isinstance(source_roots, list):
        return []

    roots: list[Path] = []
    for source_root in source_roots:
        if not isinstance(source_root, str):
            continue
        root = (project_root / source_root).resolve()
        if root.is_dir():
            roots.append(root)
    return roots


def source_roots(project_root: Path) -> list[Path]:
    """Resolve source roots for a project."""
    tach_roots = _load_tach_source_roots(project_root)
    if tach_roots:
        return tach_roots

    src = _src_dir(project_root)
    if src is not None:
        return [src]

    return [project_root]


def generated_version_files(project_root: Path) -> frozenset[Path]:
    """Resolve generated version paths configured by VCS versioning tools."""
    pyproject = project_root / "pyproject.toml"
    if not pyproject.exists():
        return frozenset()
    with pyproject.open("rb") as stream:
        data = tomllib.load(stream)

    def lookup(keys: tuple[str, ...]) -> object:
        raw: object = data
        for key in keys:
            raw = raw.get(key) if isinstance(raw, dict) else None
        return raw

    targets_path = ("tool", "hatch", "build", "targets")
    targets = lookup(targets_path)
    key_paths: list[tuple[str, ...]] = list(_GENERATED_VERSION_FILE_KEYS)
    if isinstance(targets, dict):
        key_paths.extend(
            (*targets_path, name, "hooks", "vcs", "version-file")
            for name, target in targets.items()
            if isinstance(name, str) and isinstance(target, dict)
        )

    scm_root = lookup(("tool", "setuptools_scm", "root"))
    write_to_root = project_root / scm_root if isinstance(scm_root, str) else project_root
    files: list[Path] = []
    for keys in key_paths:
        raw = lookup(keys)
        if isinstance(raw, str) and raw:
            base = write_to_root if keys[-1] == "write_to" else project_root
            files.append((base / raw).resolve())
    return frozenset(files)


def should_skip_source_file(py_file: Path, source_root: Path) -> bool:
    """Return whether a Python file should be ignored as non-production source."""
    return is_test_module_filename(py_file.name) or is_in_ignored_directory(py_file, source_root)


def is_in_ignored_directory(py_file: Path, source_root: Path) -> bool:
    """Return whether a file sits inside an ignored or hidden directory."""
    rel_parts = py_file.relative_to(source_root).parts
    return any(
        part in _IGNORED_SOURCE_DIR_NAMES or (part.startswith(".") and part != ".")
        for part in rel_parts[:-1]
    )


def is_test_source_root(source_root: Path) -> bool:
    """Return whether a source root is itself a test directory by name."""
    return source_root.name in _IGNORED_SOURCE_DIR_NAMES
