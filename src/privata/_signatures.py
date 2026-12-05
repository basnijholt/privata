"""Find same-module definitions exposed by public type signatures."""

from __future__ import annotations

import ast
from collections import defaultdict
from typing import TYPE_CHECKING

from privata._modules import dotted_name, is_public_definition_name, names_from_target

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from collections.abc import Set as AbstractSet

    from privata._models import Module


def collect_signature_reachable(
    modules: Mapping[str, Module],
    *,
    used_symbols: AbstractSet[tuple[str, str]],
    include_module_exempt_roots: bool = True,
) -> set[tuple[str, str]]:
    """Follow public signatures transitively within each defining module.

    Module exemptions seed top-level usage, not the narrower method interface.
    """
    reachable: set[tuple[str, str]] = set()
    for mod in modules.values():
        if mod.tree is None:
            continue
        definitions: dict[str, list[ast.stmt]] = defaultdict(list)
        for node in mod.tree.body:
            for name in _defined_names(node):
                if is_public_definition_name(name):
                    definitions[name].append(node)

        # Exempt definitions (e.g. Pydantic models) never appear in cross-imports.
        candidates = {symbol.name for symbol in mod.symbols}
        pending = [
            (name, False)
            for name in definitions
            if (mod.name, name) in used_symbols
            or (include_module_exempt_roots and name not in candidates)
        ]
        # A root can later be reached as a type, enabling bare-name alias edges.
        visited: set[tuple[str, bool]] = set()
        while pending:
            name, from_type = pending.pop()
            if (name, from_type) in visited:
                continue
            visited.add((name, from_type))
            reachable.add((mod.name, name))
            for node in definitions[name]:
                pending.extend(
                    (ref, True)
                    for ref in _signature_names(node, from_type=from_type)
                    if ref in definitions
                )
    return reachable


def _defined_names(node: ast.stmt) -> Iterator[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        yield node.name
    elif isinstance(node, ast.Assign):
        for target in node.targets:
            yield from names_from_target(target)
    elif isinstance(node, ast.AnnAssign):
        yield from names_from_target(node.target)
    elif hasattr(ast, "TypeAlias") and isinstance(node, ast.TypeAlias):
        yield from names_from_target(node.name)


def _signature_names(node: ast.stmt, *, from_type: bool) -> Iterator[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        yield from _function_names(node)
    elif isinstance(node, ast.ClassDef):
        yield from _class_names(node)
    elif isinstance(node, ast.AnnAssign):
        yield from _extract_type_names(node.annotation)
        marker = _annotated_type(node.annotation) or node.annotation
        if _is_typing_name(marker, "TypeAlias"):
            yield from _extract_type_names(node.value)
    elif isinstance(node, ast.Assign):
        if isinstance(node.value, ast.Call):
            for expr in _typing_call_types(node.value):
                yield from _extract_type_names(expr)
        elif (
            isinstance(node.value, ast.Subscript)
            or (isinstance(node.value, ast.BinOp) and isinstance(node.value.op, ast.BitOr))
            or (from_type and isinstance(node.value, ast.Name))
        ):
            yield from _extract_type_names(node.value)
    elif hasattr(ast, "TypeAlias") and isinstance(node, ast.TypeAlias):
        yield from _scoped_names(node, _extract_type_names(node.value))


def _scoped_names(node: ast.stmt, names: Iterable[str]) -> set[str]:
    refs = set(names)
    local_params: set[str] = set()
    for param in getattr(node, "type_params", ()):
        local_params.add(param.name)
        for expr in (getattr(param, "bound", None), getattr(param, "default_value", None)):
            refs.update(_extract_type_names(expr))
    return refs - local_params


def _function_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    args = node.args
    names = set(_extract_type_names(node.returns))
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
        if arg is not None:
            names.update(_extract_type_names(arg.annotation))
    return _scoped_names(node, names)


def _class_names(node: ast.ClassDef) -> set[str]:
    names = {name for base in node.bases for name in _extract_type_names(base)}
    for item in node.body:
        if (
            isinstance(item, ast.AnnAssign)
            and isinstance(item.target, ast.Name)
            and not item.target.id.startswith("_")
        ):
            names.update(_extract_type_names(item.annotation))
        elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
            not item.name.startswith("_")
            or (item.name.startswith("__") and item.name.endswith("__") and item.name[2:-2])
        ):
            names.update(_function_names(item))
    return _scoped_names(node, names)


def _typing_call_types(node: ast.Call) -> Iterator[ast.expr]:
    name = (dotted_name(node.func) or "").rpartition(".")[2]
    match name:
        case "TypeVar":
            yield from node.args[1:]
            keywords = {"bound", "default"}
        case "ParamSpec" | "TypeVarTuple":
            keywords = {"default"}
        case "NewType":
            yield from node.args[1:2]
            keywords = {"tp"}
        case "ForwardRef":
            yield from node.args[:1]
            keywords = {"arg"}
        case "TypedDict" | "NamedTuple":
            for fields in node.args[1:2]:
                yield from _field_types(fields)
            options = {"total", "closed"} if name == "TypedDict" else set()
            yield from (kw.value for kw in node.keywords if kw.arg and kw.arg not in options)
            return
        case _:
            return
    yield from (kw.value for kw in node.keywords if kw.arg in keywords)


def _field_types(node: ast.expr) -> Iterator[ast.expr]:
    if isinstance(node, ast.Dict):
        yield from node.values
    elif isinstance(node, (ast.List, ast.Tuple)):
        for pair in node.elts:
            match pair:
                case ast.Tuple(elts=[_, field_type]):
                    yield field_type


def _is_typing_name(node: ast.expr, name: str) -> bool:
    return dotted_name(node) in {name, f"typing.{name}", f"typing_extensions.{name}"}


def _annotated_type(node: ast.expr) -> ast.expr | None:
    if (
        isinstance(node, ast.Subscript)
        and _is_typing_name(node.value, "Annotated")
        and isinstance(node.slice, ast.Tuple)
        and node.slice.elts
    ):
        return node.slice.elts[0]
    return None


def _extract_type_names(expr: ast.expr | None, *, parse_strings: bool = True) -> Iterator[str]:
    """Walk type syntax only; do not treat arbitrary runtime expressions as types."""
    match expr:
        case ast.Name(id=name):
            yield name
        case ast.Attribute(value=value):
            yield from _extract_type_names(value, parse_strings=parse_strings)
        case ast.Subscript(value=value, slice=slice_expr):
            yield from _extract_type_names(value, parse_strings=parse_strings)
            yield from _extract_type_names(
                _annotated_type(expr) or slice_expr,
                parse_strings=parse_strings and not _is_typing_name(value, "Literal"),
            )
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            yield from _extract_type_names(left, parse_strings=parse_strings)
            yield from _extract_type_names(right, parse_strings=parse_strings)
        case ast.Tuple(elts=items) | ast.List(elts=items):
            for item in items:
                yield from _extract_type_names(item, parse_strings=parse_strings)
        case ast.Constant(value=str() as text) if parse_strings:
            try:
                parsed = ast.parse(text, mode="eval")
            except (SyntaxError, UnicodeEncodeError):
                return
            yield from _extract_type_names(parsed.body, parse_strings=False)
