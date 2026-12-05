"""Find same-module definitions exposed by public type signatures."""

from __future__ import annotations

import ast
from collections import defaultdict
from typing import TYPE_CHECKING

from privata._modules import defined_names, dotted_name, is_public_definition_name

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from collections.abc import Set as AbstractSet

    from privata._models import Module

_TYPING_MODULES = {"typing", "typing_extensions"}
_TYPING_CONSTRUCTORS = {
    "ForwardRef",
    "NamedTuple",
    "NewType",
    "ParamSpec",
    "TypedDict",
    "TypeVar",
    "TypeVarTuple",
}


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
        syntax = _TypeSyntax(mod.tree)
        definitions: dict[str, list[ast.stmt]] = defaultdict(list)
        for node in mod.tree.body:
            for name in defined_names(node):
                definitions[name].append(node)

        # Exempt definitions (e.g. Pydantic models) never appear in cross-imports.
        candidates = {symbol.name for symbol in mod.symbols}
        pending = [
            (name, False)
            for name in definitions
            if is_public_definition_name(name)
            and (
                (mod.name, name) in used_symbols
                or (include_module_exempt_roots and name not in candidates)
            )
        ]
        # A root can later be reached as a type, enabling bare-name alias edges.
        visited: set[tuple[str, bool]] = set()
        while pending:
            name, from_type = pending.pop()
            if (name, from_type) in visited:
                continue
            visited.add((name, from_type))
            if is_public_definition_name(name):
                reachable.add((mod.name, name))
            for node in definitions[name]:
                refs = set(syntax.signature_names(node, from_type=from_type)) & definitions.keys()
                if (
                    not from_type
                    and isinstance(node, ast.Assign)
                    and _is_implicit_alias(node.value)
                    and (
                        not syntax.is_type_expression(node.value)
                        or not _are_type_definitions(refs, definitions, syntax)
                    )
                ):
                    continue
                pending.extend((ref, True) for ref in refs)
    return reachable


def _is_implicit_alias(value: ast.expr) -> bool:
    return isinstance(value, ast.Subscript) or (
        isinstance(value, ast.BinOp) and isinstance(value.op, ast.BitOr)
    )


def _are_type_definitions(
    names: set[str], definitions: Mapping[str, list[ast.stmt]], syntax: _TypeSyntax
) -> bool:
    """Reject runtime operands unless an annotation established a type context."""
    pending = list(names)
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in definitions.get(name, ()):
            if isinstance(node, ast.Assign) and (
                isinstance(node.value, ast.Name) or _is_implicit_alias(node.value)
            ):
                if not syntax.is_type_expression(node.value):
                    return False
                pending.extend(syntax.names(node.value))
            elif not syntax.declares_type(node):
                return False
    return True


def _typing_aliases(tree: ast.Module) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _TYPING_MODULES:
                    aliases[alias.asname or alias.name] = alias.name
        elif (
            isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in _TYPING_MODULES
        ):
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


class _TypeSyntax:
    """Read type syntax using one module's typing import aliases."""

    def __init__(self, tree: ast.Module) -> None:
        self._aliases = _typing_aliases(tree)
        self._typed_dicts: set[ast.ClassDef] = set()
        typed_dict_names: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                bases = (b.value if isinstance(b, ast.Subscript) else b for b in node.bases)
                if any(
                    self._typing_kind(b) == "TypedDict" or dotted_name(b) in typed_dict_names
                    for b in bases
                ):
                    typed_dict_names.add(node.name)
                    self._typed_dicts.add(node)

    def _typing_kind(self, node: ast.expr) -> str:
        head, dot, tail = (dotted_name(node) or "").partition(".")
        resolved = self._aliases.get(head, head) + dot + tail
        module, _, name = resolved.rpartition(".")
        return name if not module or module in _TYPING_MODULES else ""

    def _is_type_alias(self, annotation: ast.expr) -> bool:
        return self._typing_kind(self._annotated_type(annotation) or annotation) == "TypeAlias"

    def declares_type(self, node: ast.stmt) -> bool:
        if isinstance(node, ast.ClassDef):
            return True
        if isinstance(node, ast.AnnAssign):
            return self._is_type_alias(node.annotation)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            return self._typing_kind(node.value.func) in _TYPING_CONSTRUCTORS
        return hasattr(ast, "TypeAlias") and isinstance(node, ast.TypeAlias)

    def signature_names(self, node: ast.stmt, *, from_type: bool) -> Iterator[str]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield from self._function_names(node)
        elif isinstance(node, ast.ClassDef):
            yield from self._class_names(node)
        elif isinstance(node, ast.AnnAssign):
            yield from self.names(node.annotation)
            if self._is_type_alias(node.annotation):
                yield from self.names(node.value)
        elif isinstance(node, ast.Assign):
            if isinstance(node.value, ast.Call):
                for expr in self._typing_call_types(node.value):
                    yield from self.names(expr)
            elif _is_implicit_alias(node.value) or (from_type and isinstance(node.value, ast.Name)):
                yield from self.names(node.value)
        elif hasattr(ast, "TypeAlias") and isinstance(node, ast.TypeAlias):
            yield from self._scoped_names(node, self.names(node.value))

    def _scoped_names(self, node: ast.stmt, names: Iterable[str]) -> set[str]:
        refs = set(names)
        local_params: set[str] = set()
        for param in getattr(node, "type_params", ()):
            local_params.add(param.name)
            for expr in (getattr(param, "bound", None), getattr(param, "default_value", None)):
                refs.update(self.names(expr))
        return refs - local_params

    def _function_names(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
        args = node.args
        names = set(self.names(node.returns))
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
            if arg is not None:
                names.update(self.names(arg.annotation))
        return self._scoped_names(node, names)

    def _class_names(self, node: ast.ClassDef) -> set[str]:
        names = {name for base in node.bases for name in self.names(base)}
        typed_dict = node in self._typed_dicts
        for item in node.body:
            if (
                isinstance(item, ast.AnnAssign)
                and isinstance(item.target, ast.Name)
                and (typed_dict or not item.target.id.startswith("_"))
            ):
                names.update(self.names(item.annotation))
            elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                not item.name.startswith("_")
                or (item.name.startswith("__") and item.name.endswith("__") and item.name[2:-2])
            ):
                names.update(self._function_names(item))
        return self._scoped_names(node, names)

    def _typing_call_types(self, node: ast.Call) -> Iterator[ast.expr]:
        name = self._typing_kind(node.func)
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

    def _annotated_type(self, node: ast.expr) -> ast.expr | None:
        if (
            isinstance(node, ast.Subscript)
            and self._typing_kind(node.value) == "Annotated"
            and isinstance(node.slice, ast.Tuple)
            and node.slice.elts
        ):
            return node.slice.elts[0]
        return None

    def is_type_expression(self, expr: ast.expr, *, literal_values: bool = False) -> bool:
        """Reject runtime-only syntax when inferring an unannotated type alias."""
        children: tuple[ast.expr, ...]
        match expr:
            case ast.Attribute(value=value) | ast.Starred(value=value):
                children = (value,)
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                children = (left, right)
            case ast.Subscript(value=value, slice=slice_expr):
                return self.is_type_expression(value) and self.is_type_expression(
                    self._annotated_type(expr) or slice_expr,
                    literal_values=self._typing_kind(value) == "Literal",
                )
            case ast.Tuple(elts=items) | ast.List(elts=items):
                return all(
                    self.is_type_expression(item, literal_values=literal_values) for item in items
                )
            case ast.Constant(value=value):
                return (
                    literal_values or isinstance(value, str) or value is None or value is Ellipsis
                )
            case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int())):
                return literal_values
            case _:
                return isinstance(expr, ast.Name)
        return all(self.is_type_expression(child) for child in children)

    def names(self, expr: ast.expr | None, *, string_depth: int = 2) -> Iterator[str]:
        """Walk type syntax only; do not treat arbitrary runtime expressions as types."""
        match expr:
            case ast.Name(id=name):
                yield name
            case ast.Attribute(value=value) | ast.Starred(value=value):
                yield from self.names(value, string_depth=string_depth)
            case ast.Subscript(value=value, slice=slice_expr):
                yield from self.names(value, string_depth=string_depth)
                yield from self.names(
                    self._annotated_type(expr) or slice_expr,
                    string_depth=0 if self._typing_kind(value) == "Literal" else string_depth,
                )
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                yield from self.names(left, string_depth=string_depth)
                yield from self.names(right, string_depth=string_depth)
            case ast.Tuple(elts=items) | ast.List(elts=items):
                for item in items:
                    yield from self.names(item, string_depth=string_depth)
            case ast.Constant(value=str() as text) if string_depth:
                try:
                    parsed = ast.parse(text, mode="eval")
                except (SyntaxError, ValueError):
                    return
                yield from self.names(parsed.body, string_depth=string_depth - 1)


def _field_types(node: ast.expr) -> Iterator[ast.expr]:
    if isinstance(node, ast.Dict):
        yield from node.values
    elif isinstance(node, (ast.List, ast.Tuple)):
        for pair in node.elts:
            match pair:
                case ast.Tuple(elts=[_, field_type]):
                    yield field_type
