# Privata

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/basnijholt/privata/actions/workflows/ci.yml/badge.svg)](https://github.com/basnijholt/privata/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/privata.svg)](https://pypi.org/project/privata/)
[![Python Versions](https://img.shields.io/pypi/pyversions/privata.svg)](https://pypi.org/project/privata/)
[![Docs](https://img.shields.io/badge/docs-privata.nijho.lt-blue)](http://privata.nijho.lt/)

<img src="docs/assets/logo.svg" alt="Privata logo" align="right" width="120" />

Find Python code that looks public but is only used privately.

Privata is a static checker for keeping module boundaries intentional.
It scans your production Python modules and reports interface drift such as:

- public top-level functions, classes, variables, and type aliases that are only used inside their own module
- public methods such as `Service.helper` that no other production module ever refers to (opt in with `--methods`)
- imports of private modules such as `pkg._internal` from outside their owning package subtree
- imports and module-qualified accesses of another production module's private top-level symbols, such as `pkg.service._Helper`
- literal `__all__` declarations that are stale, incomplete, or exporting names that do not exist
- stale literal Tach interface targets
- explicit re-exports and indirect symbol imports (opt in with `--no-reexports`)

It is designed for packages and applications where `helper()` should become `_helper()` once it is no longer part of the production interface.
Test imports do not count, so tests can still reach internals without forcing those internals to stay public.

## Example

Given:

```python
# src/example/service.py
def helper() -> int:
    return 1


def run() -> int:
    return helper()
```

Privata reports:

```text
Found 1 public symbol that could be made private:

  src/example/service.py:1: function `helper`
```

## Install

```bash
uv tool install privata
```

For local development:

```bash
uv sync --extra dev --group docs
uv run pre-commit install
```

## Usage

Run Privata from a project root:

```bash
privata .
```

Privata uses `tach.toml` `source_roots` when present.
Otherwise it prefers `src/` when that directory exists, and falls back to scanning the project root while ignoring tests, virtualenvs, build output, docs output, and hidden tooling directories.

Pass `--require-all` to require an accurate `__all__` assigned once as a literal list or tuple of strings.
Missing declarations are allowed in `__main__.py` and in any module that is empty or contains only a docstring and/or `__future__` imports.
Generated VCS version files configured in `pyproject.toml` are exempt from unused-symbol, method, and export checks.
With this flag, listing a local name in a regular module's `__all__` does not exempt it from unused-symbol checks or protect its methods when `--methods` is on. Package `__init__.py` exports and facade re-exports still count as public API.

Pass `--no-reexports` to forbid re-exporting imported names through a literal `__all__` or an explicit `from ... import Name as Name` / `import name as name`.
It also requires production code to import symbols from their defining modules rather than through a facade, including when reading a symbol as an attribute of an imported module.
To keep an intentional facade for external callers, add an exception in `pyproject.toml`:

```toml
[tool.privata.allow-reexports]
"example" = ["Service", "run"]
"example.compat" = "*"
```

`"*"` allows any re-export in that module. Unknown modules and unused exceptions are reported. Allowlisting a facade does not allow production code to import symbols through it.

If `tach.toml` is present, Privata always checks literal `[[interfaces]]` targets for missing modules or symbols. It understands dotted exposures such as `from = ["pkg.teams"]` with `expose = ["resume.fn"]` and skips regex patterns.

Use Privata as a pre-commit hook in another repository:

```yaml
repos:
  - repo: https://github.com/basnijholt/privata
    rev: v0.11.1
    hooks:
      - id: privata
```

Run `pre-commit autoupdate` to move `rev` to the newest release.

For a less strict setup that only runs when requested:

```yaml
repos:
  - repo: https://github.com/basnijholt/privata
    rev: v0.11.1
    hooks:
      - id: privata-manual
```

```bash
pre-commit run --hook-stage manual privata-manual --all-files
```

Full output can include multiple issue types (`--methods` adds the method section):

```text
Found 2 public symbols that could be made private:

  src/example/service.py:12: function `helper`
  src/example/service.py:21: class `InternalState`

Found 2 public methods in 1 class that could be made private:

  src/example/service.py:21: class `InternalState` (2 of 5 public methods)
      reset:25, drain:31

Found 1 private module import outside the owning package subtree:

  src/example/api.py:3: imports private module `example.worker._runtime`

Found 1 private symbol import from production modules:

  src/example/api.py:4: imports private symbol `example.worker.runtime._Helper`

Found 1 __all__ export issue:

  src/example/__init__.py:5: public name `Service` missing from __all__
```

If the project is clean:

```text
No module privacy issues found.
```

## What Privata Checks

- Public top-level functions, classes, variables, and type aliases in production source roots.
- Whether those symbols are imported by another production module or exposed, directly or transitively, in a public type signature in their own module.
- Public methods of plain classes, and whether any other production module refers to them by name.
- Whether private modules such as `pkg._internal` are imported outside their containing package subtree.
- Whether private top-level symbols are imported from another production module or accessed through it (e.g. `import mod; mod._helper()`). Reads, writes, and deletes all count.
- Whether literal `__all__` declarations accurately list public exports. A module-level `__getattr__` allows lazy exports; the `__getattr__` and `__dir__` hooks do not have to be listed.
- Console entry points in `pyproject.toml`.
- Uvicorn entry points in shell scripts and Dockerfiles.
- Symbols exported through package `__init__.py` and `__all__`.
- Literal Tach `[[interfaces]]` entries, when `tach.toml` is present, including stale module and symbol names.
- Module names defined by more than one file across source roots (e.g. `src/utils.py` next to `tests/utils.py`, or `pkg.py` next to `pkg/__init__.py`). Such names are ambiguous at import time and only one file per name can be scanned, so Privata reports the collision instead of silently picking one.
- Source files that cannot be parsed. A skipped file stops contributing references, so unrelated modules gain findings that are not real while genuine findings disappear. Privata reports the file first and fails the check, rather than reporting results it cannot stand behind. The usual cause is running Privata on an interpreter older than the syntax in the project, such as scanning a project that uses `type X = ...` on Python 3.11.

### Methods

A public method is reported when no other production module mentions its name, either as an attribute access such as `service.helper()` or as a string literal such as `getattr(service, "helper")`.
Calling a method inside its defining module does not keep it public.
Matching is intentionally name-based rather than receiver-aware, so an unrelated attribute with the same name in another module conservatively suppresses the report.

Because a method name can be owned by something Privata cannot see, the method check only looks at plain classes.
It skips:

- classes with a base class other than `object`, since the base may define the contract
- classes that another class in the project subclasses, since renaming a base method would strand the override under its old name
- classes that reach attributes by a computed name, such as `getattr(self, "visit_" + kind)`, since such a class may call any of its own methods without ever spelling the name out
- classes with class keywords such as `metaclass=`, and classes with decorators other than `@dataclass` and `@final`
- private classes, classes listed in their own module's `__all__` (subject to `--require-all` above), classes re-exported by a package `__init__.py` or a facade, and classes exposed through entry points or Tach interfaces
- classes exposed in the public type signatures of eligible `__all__` exports, re-exports, entry points, or Tach interfaces
- methods with decorators other than `@property`, `@staticmethod`, `@classmethod`, `@cached_property`, `@cache`, `@lru_cache`, and `@final`, since another decorator may register the method under its current name
- methods that call the same method through `super()`, since cooperative mixins must preserve that name
- dunder methods, methods that are already private, and classes nested inside functions or other classes

Detection of computed attribute names is deliberately shallow: it looks for `getattr`, `setattr`, `hasattr`, and `delattr` called with a name Privata cannot read as a literal.
Dispatch that Privata cannot see at all is **not supported** and will produce false positives. That includes a lookup table of bound methods assembled in another module, a name forwarded through `**kwargs`, `operator.attrgetter`, and anything reached through `eval` or `globals()`.
If your code dispatches that way, use a Tach interface entry, `# privata: ignore`, or an `__all__` exemption where applicable.

Privata intentionally ignores imports from `tests/`.
If only tests import a symbol, Privata treats that symbol as private.

**Exception — test helper modules in a test source root:** when `tach.toml` lists a directory such as `tests/` under `source_roots`, non-test files inside that root (e.g. `tests/something.py`) are scanned as ordinary modules. Imports from co-located test files *do* count as cross-module usage in this case, because those helper modules exist solely to serve the test suite. A symbol that at least one test file imports is treated as public; a symbol that no test file imports is still flagged as a private candidate.
For methods, a test file that imports a helper module certifies every method name that file mentions. Attribution is per file rather than per receiver, so a helper a test never imports is still checked, while a helper it does import is credited generously.

## Development

```bash
uv run pytest  # enforces 100% coverage
uv run pre-commit run --all-files
uv build
```
