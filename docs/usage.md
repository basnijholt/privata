---
icon: lucide/terminal
---

# Usage

## Command

```bash
privata <project-root>
```

The command scans production Python source roots under `<project-root>`.
It uses `tach.toml` `source_roots` when present, otherwise prefers `src/`, otherwise scans the project root while ignoring tests, virtualenvs, build output, docs output, and hidden tooling directories.

## Pre-Commit

Add Privata to another repository's `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/basnijholt/privata
    rev: v0.10.0
    hooks:
      - id: privata
```

The hook runs `privata .` once per commit, so it checks the repository as a whole instead of only the changed files.
Run `pre-commit autoupdate` to move `rev` to the newest release.

For a less strict setup, use the manual hook:

```yaml
repos:
  - repo: https://github.com/basnijholt/privata
    rev: v0.10.0
    hooks:
      - id: privata-manual
```

Then run it on demand:

```bash
pre-commit run --hook-stage manual privata-manual --all-files
```

## Public Symbols

Privata reports top-level public symbols that appear to be used only inside their defining module:

```python
def helper() -> int:
    return 1
```

If `helper` is only used inside its own module, Privata reports it as a candidate for `_helper`.

## Public Methods

Privata can also report public methods that no other production module refers to.
This check is **off by default**; pass `--methods` to turn it on:

```bash
privata . --methods
```

It is opt-in because attribute access in Python is dynamic, so the check cannot see every caller, and on a large codebase it reports far more than the other checks.
Turn it on once you have decided the extra noise is worth it for a given project.
To enable it in the pre-commit hook above, add `args: [--methods]` to the hook entry.

The library entry point `find_method_candidates` is unaffected by the flag and always reports.

```python
class Service:
    def run(self) -> int:
        return self.helper()

    def helper(self) -> int:
        return 1
```

If another module calls `Service().run()` but nothing outside `service.py` mentions `helper`, Privata reports `helper` as a candidate for `_helper`.

Findings are grouped by the class that owns them, and each group leads with how much of the class it covers:

```text
Found 13 public methods in 2 classes that could be made private:

  src/pkg/tracker.py:64: class `DefinedVariableTracker` (12 of 14 public methods)
      is_defined:71, record_definition:78, next_branch:85, skip_branch:92
  src/pkg/messages.py:40: class `MessageBuilder` (1 of 143 public methods)
      are_type_names_disabled:207
```

The `n of m` count separates two different findings. Twelve of fourteen is one question about the class: is it internal to its module? One of a hundred and forty-three is a single helper that leaked.
A method counts as used when another production module accesses the name as an attribute, such as `service.helper()`, or names it in a string literal, such as `getattr(service, "helper")`.
Calling a method inside its defining module or from tests does not keep it public.
Matching is intentionally name-based rather than receiver-aware, so an unrelated attribute with the same name in another module conservatively suppresses the report.

The name of a method can belong to something Privata cannot see, such as a framework base class or a registry, so the check only inspects plain classes and undecorated methods.
Privata skips:

- classes with a base class other than `object`, since the base may define the method contract
- classes that another class in the project subclasses, since a subclass may override the method and renaming the base method would strand that override under its old name
- classes with class keywords such as `metaclass=`
- classes with decorators other than `@dataclass` and `@final`
- private classes, classes listed in their own module's `__all__` (subject to [`--require-all`](#export-validation)), classes re-exported by a package `__init__.py` or a facade, and classes exposed through entry points or a Tach interface
- classes exposed in the public type signatures of eligible `__all__` exports, re-exports, entry points, or Tach interfaces
- classes nested inside functions or other classes
- dunder methods and methods that are already private
- methods carrying any decorator other than `@property`, `@staticmethod`, `@classmethod`, `@cached_property`, `@cache`, `@lru_cache`, and `@final`
- methods that call the same method through `super()`, since cooperative mixins must preserve that name

The decorator rule is what keeps route handlers, Pydantic validators, pytest fixtures, and Celery tasks out of the report: those methods are registered under their current name by a decorator.

### Dispatch Privata cannot see

The computed-name rule covers `getattr`, `setattr`, `hasattr`, and `delattr` called with a name that is not a string literal, which is the common visitor and handler shape:

```python
class Converter:
    def visit(self, node):
        return getattr(self, "visit_" + type(node).__name__)(node)
```

Every method of `Converter` is left alone, because the dispatch could reach any of them.

Dispatch that does not go through those builtins is **not supported**, and Privata will report false positives for it.
That includes a table of bound methods assembled in another module, a method name forwarded through `**kwargs`, `operator.attrgetter`, and anything reached through `eval` or `globals()`.
There is no reliable way to see those statically, so Privata does not try.
Suppress such a method with a Tach interface entry, `# privata: ignore`, or an `__all__` exemption where applicable.

## Private Module Imports

Private modules are modules whose dotted path contains a private segment:

```text
package._internal
package.feature._runtime
```

Those modules can be imported from inside their owning package subtree.
Imports from outside that subtree are reported.

## Private Symbol Imports

Private top-level symbols are functions, classes, variables, or type aliases whose names begin with a single underscore:

```python
class _RuntimeService:
    pass
```

The private symbol import check reports direct imports and module-qualified reads, writes, and deletes by another production module.
For example, both `from pkg.impl import _RuntimeService` and `from pkg import impl; impl._RuntimeService()` are reported.
Tests are ignored, so tests can still use internals without making them public.

## What Counts As Public Use

The following keep a symbol public:

- another module under a production source root imports the symbol, or refers to the method name
- a package `__init__.py` re-exports the symbol, or a facade module imports it and names it in `__all__`
- the symbol's defining module lists it in a literal `__all__` (subject to [`--require-all`](#export-validation))
- `pyproject.toml` lists the symbol as a console or GUI script entry point
- a shell script or Dockerfile launches the symbol as a Uvicorn app
- `tach.toml` exposes the symbol through a `[[interfaces]]` entry
- a public type signature in the same module exposes the symbol, directly or transitively (also with `--require-all`)

Imports from tests do not count.

## Export Validation

When a module declares a literal `__all__`, Privata validates that it is exact.
Names listed in `__all__` must be bound by the module unless it has a module-level `__getattr__` hook for lazy exports ([PEP 562](https://peps.python.org/pep-0562/)).
The `__getattr__` and `__dir__` hooks do not have to be listed, but other public top-level definitions still do.
Private exports are reported even if they could be resolved lazily.
Use underscore-prefixed imports or helpers for implementation details that should not be exported.

By default, Privata does not report missing or non-literal `__all__` declarations. To require `__all__` as a literal list or tuple of strings, run:

```bash
privata . --require-all
```

With `--require-all`, assign the literal once at module level rather than setting it conditionally or modifying it later.
Missing declarations are allowed in `__main__.py` and in any module that is empty or contains only a docstring and/or `__future__` imports. An invalid declaration is still reported in these files.
Generated version files configured in `pyproject.toml` for hatch-vcs, setuptools-scm, or versioningit are exempt from unused-symbol, method, and export checks. Private import rules still apply.
Listing a local symbol in a regular module's `__all__` no longer exempts it from the unused-symbol check. With `--methods`, listing a local class likewise does not exempt its methods. Package `__init__.py` exports and explicit facade re-exports still count as public API.

## Re-exports and Indirect Imports

Use `privata . --no-reexports` to require production modules to use symbols from the modules that define them.
The flag reports both sides of a facade:

- A module explicitly publishes an imported name in a literal `__all__`, or at module scope writes `from package import Name as Name` or `import package as package`.
- A production module imports a symbol indirectly (`from pkg.facade import Service`) or reads it from an imported module (`facade.Service`). When Privata can trace the definition, it suggests the defining module. Test files are not checked for indirect imports.

A plain import is not a re-export by itself. Simple aliases of imports still count if exported through `__all__`.
Privata checks star imports against the source module's literal `__all__` when available. Imports made only under `TYPE_CHECKING` do not count as runtime exports, but are still checked in production consumers.
A real submodule is not an indirect symbol import; neither is a name a module defines itself, such as a lazy export in a literal `__all__` supplied by a module-level `__getattr__`.

To preserve an intentional public facade, put the allowed names in `pyproject.toml`:

```toml
[tool.privata.allow-reexports]
"pkg" = ["Service", "run"]
"pkg.compat" = "*"
```

Keys are dotted module names; quote keys containing dots so TOML doesn't interpret them as nested tables. The values are lists of exact exported names or `"*"` to allow all explicit re-exports from a module.
Privata reports unknown modules, stale names, and empty or unused wildcard exceptions when `--no-reexports` is enabled.
The `[tool.privata]` configuration is validated on every scan, even without `--no-reexports`. Invalid config is a command error (exit status `2`).
The allowlist is for making a public API available to external callers; production code within the project must still import directly from the defining module.
To enable the check in pre-commit, add `args: [--no-reexports]` to the hook entry.

## Tach Interface Validation

When `tach.toml` is present, Privata checks literal module and symbol names in `[[interfaces]]` even without `--no-reexports`:

```toml
[[interfaces]]
from = ["pkg.teams"]
expose = ["resume.fn", "resume", ".*"]
```

Here `resume.fn` exposes `fn` in `pkg.teams.resume`, and `resume` exposes the submodule itself. Missing literal targets are reported. Pattern entries such as `".*"` or `"Foo.*"` are skipped, and modules that could not be parsed are reported separately.
This check inspects `.py` sources; it cannot see compiled extensions that have no `.py` source.

## Suppressing Findings

Add a `# privata: ignore` comment on an import or module-qualified private symbol access to suppress that specific finding:

```python
from pkg._internal import helper  # privata: ignore
import pkg._internal  # privata: ignore
from pkg.impl import _Service  # privata: ignore
from pkg import impl
impl._Service()  # privata: ignore
```

The same comment works on a `def` line to keep a public method out of the report:

```python
class Service:
    def run(self) -> int:  # privata: ignore
        return 1
```

For `--no-reexports`, the comment also suppresses explicit `as` re-exports and indirect symbol imports or attribute reads on that line. Use the allowlist for intentional `__all__` re-exports.

The comment suppresses only the finding on that line. Other issues in the same file are still reported.
For a multi-line attribute expression, put the comment on the reported line: the line where the expression starts.

In multi-line imports, each imported name is reported on its own line, so put the comment on the line of the name you want to suppress.
A comment on the `from ...` header line only suppresses findings about the imported module itself, not the names inside the parentheses:

```python
from pkg.impl import (
    _Service,  # privata: ignore
    _Helper,  # still reported
)
```

## Framework Exceptions

Privata skips common framework-owned names:

- FastAPI route handlers and related request/response models
- Typer command callbacks
- framework app/router objects created with `FastAPI`, `APIRouter`, or `Typer`
- module-level `logger`

These names are often public by framework convention even when they are not imported from another production module.
