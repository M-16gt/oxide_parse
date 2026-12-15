"""Portable numeric functions. The loader only interprets the restricted AST."""
from __future__ import annotations

import ast
import inspect
import keyword
import math
import textwrap
from copy import deepcopy
from functools import update_wrapper
from typing import Any, Callable, Dict, List, Optional

from .expr import Expr, T, _fragment

_BIN = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
    ast.Pow: "**", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^", ast.LShift: "<<", ast.RShift: ">>",
}
_CMP = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
_MATH = {"sqrt", "cbrt", "hypot", "log", "exp", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "floor", "ceil"}
_BUILTINS = {"abs", "min", "max", "round", "int"}
_RESERVED = _BUILTINS | {"T", "math", "fn", "schema"}


def _identifier(name: Any) -> str:
    if (not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name)
            or name.startswith("_") or name in _RESERVED):
        raise ValueError(f"invalid portable function or variable name {name!r}")
    return name


def _merge(target: dict, defs: dict) -> None:
    for name, definition in defs.items():
        if name in target and target[name] != definition:
            raise ValueError(f"conflicting definitions for {name!r}")
        target[name] = definition


class _Call(dict):
    """Carry definitions until the surrounding DSL expression is serialized."""

    integration: Any = None

    def __init__(self, name: str, args: tuple, definitions: dict):
        super().__init__(call={"fn": name, "args": [_fragment(arg) for arg in args]})
        self.definitions = definitions


def _collect(ir: dict) -> dict:
    """Hoist only reachable definitions. Never inspect literal payloads."""
    defs: dict = {}
    integrations = []

    def walk(value: Any) -> Any:
        if not isinstance(value, (list, dict)):
            return value
        # Only copy the paths containing _Call. Existing pipelines can be
        # shared by multiple schemas and must never be modified in place.
        result = value
        if isinstance(value, _Call):
            _merge(defs, value.definitions)
            if value.integration is not None:
                integrations.append(value.integration)
            result = dict(value)
        for key, child in (enumerate(value) if isinstance(value, list) else value.items()):
            if isinstance(child, (list, dict)):
                item = walk(child)
                if item is not child:
                    if result is value:
                        result = value.copy()
                    result[key] = item
        return result

    schema = walk(ir)
    result = {"defs": deepcopy(defs), "schema": schema} if defs else schema
    if integrations:
        from .integrations import _pack

        return _pack(result, integrations)
    return result


class _Function:
    def __init__(self, node: ast.FunctionDef, scope: dict, original: Optional[Callable[..., Any]] = None):
        self.name = _identifier(node.name)
        self.original = original
        self.definitions: Dict[str, Any] = {}
        args = node.args
        if args.defaults or args.vararg or args.kwarg or args.kwonlyargs or not 1 <= len(args.posonlyargs + args.args) <= 32:
            raise ValueError("@fn requires 1..32 positional parameters without defaults")
        self.params = [_identifier(p.arg) for p in args.posonlyargs + args.args]
        known = set(self.params)
        inputs = set(self.params)
        if len(known) != len(self.params):
            raise ValueError("duplicate @fn parameter")

        def encode(x: ast.expr) -> Any:
            if isinstance(x, ast.Name) and x.id in known:
                return x.id
            if isinstance(x, ast.Constant) and isinstance(x.value, (int, float)) and not isinstance(x.value, bool) and math.isfinite(x.value):
                return x.value
            if isinstance(x, ast.Tuple) and 2 <= len(x.elts) <= 32:
                return ["tuple", *(encode(e) for e in x.elts)]
            if isinstance(x, ast.UnaryOp) and isinstance(x.op, (ast.UAdd, ast.USub)):
                return ["neg" if isinstance(x.op, ast.USub) else "pos", encode(x.operand)]
            if isinstance(x, ast.BinOp) and type(x.op) in _BIN:
                return [_BIN[type(x.op)], encode(x.left), encode(x.right)]
            if isinstance(x, ast.UnaryOp) and isinstance(x.op, ast.Not):
                return ["==", encode(x.operand), 0]
            if isinstance(x, ast.BoolOp):
                op = "and" if isinstance(x.op, ast.And) else "or"
                result = encode(x.values[-1])
                for part in reversed(x.values[:-1]):
                    result = [op, encode(part), result]
                return result
            if isinstance(x, ast.IfExp):
                return ["if", encode(x.test), encode(x.body), encode(x.orelse)]
            if isinstance(x, ast.Compare) and all(type(op) in _CMP for op in x.ops):
                values = [encode(x.left), *(encode(v) for v in x.comparators)]
                tests = [[_CMP[type(op)], values[i], values[i + 1]] for i, op in enumerate(x.ops)]
                result = tests[-1]
                for test in reversed(tests[:-1]):
                    result = ["if", test, result, 0]
                return result
            if isinstance(x, ast.Call) and not x.keywords:
                if isinstance(x.func, ast.Name) and x.func.id not in known:
                    name = x.func.id
                    dep = scope.get(name)
                    if isinstance(dep, _Function):
                        if len(x.args) != len(dep.params):
                            raise ValueError(f"@fn {name} expects {len(dep.params)} arguments")
                        _merge(self.definitions, dep.definitions)
                        name = "@" + dep.name
                    elif name not in _BUILTINS or name in scope:
                        raise ValueError(f"unsupported @fn call {name!r}")
                elif (isinstance(x.func, ast.Attribute) and isinstance(x.func.value, ast.Name)
                      and x.func.value.id == "math" and x.func.attr in _MATH):
                    name = x.func.attr
                else:
                    raise ValueError("unsupported @fn call")
                # Rust's base-16 parser already strips an optional hash.
                # Fold this exact Python spelling without allowing method calls.
                if name == "int" and len(x.args) == 2:
                    raw, radix = x.args
                    if (isinstance(radix, ast.Constant) and type(radix.value) is int and radix.value == 16
                            and isinstance(raw, ast.Call) and not raw.keywords
                            and isinstance(raw.func, ast.Attribute) and raw.func.attr == "removeprefix"
                            and len(raw.args) == 1 and isinstance(raw.args[0], ast.Constant)
                            and raw.args[0].value == "#"):
                        if not isinstance(raw.func.value, ast.Name) or raw.func.value.id not in inputs:
                            raise ValueError("@fn int expects an unmodified input parameter")
                        return ["int", raw.func.value.id, 16]
                args = [encode(v) for v in x.args]
                if name in ("min", "max") and len(args) >= 2:
                    result = args[0]
                    for arg in args[1:]:
                        result = [name, result, arg]
                    return result
                if name == "log" and len(args) == 2:
                    return ["/", ["log", args[0]], ["log", args[1]]]
                if name == "int" and len(args) == 2:
                    if not isinstance(args[0], str) or args[0] not in inputs or type(args[1]) is not int or not 2 <= args[1] <= 36:
                        raise ValueError("@fn int expects an input and constant base 2..36")
                    # Old 'int' IR allowed a leading # for base 16. Keep old plans readable.
                    return ["int_strict" if args[1] == 16 else "int", *args]
                if not name.startswith("@"):
                    arity = 2 if name in ("min", "max", "atan2", "hypot") else 1
                    if len(args) != arity:
                        raise ValueError(f"@fn {name} expects {arity} argument(s)")
                return [name, *args]
            raise ValueError(f"unsupported @fn expression at line {x.lineno}: {type(x).__name__}")

        statements = node.body
        if (statements and isinstance(statements[0], ast.Expr) and isinstance(statements[0].value, ast.Constant)
                and isinstance(statements[0].value.value, str)):
            statements = statements[1:]
        if not statements or not isinstance(statements[-1], ast.Return) or statements[-1].value is None:
            raise ValueError("@fn needs a final return expression")
        body = []
        for stmt in statements[:-1]:
            if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                raise ValueError("@fn only allows local assignments followed by return")
            target = stmt.targets[0]
            names = target.elts if isinstance(target, ast.Tuple) else [target]
            if not names or not all(isinstance(n, ast.Name) for n in names):
                raise ValueError("invalid @fn assignment target")
            keys = [_identifier(n.id) for n in names if isinstance(n, ast.Name)]
            body.append([keys, encode(stmt.value)])
            known.update(keys)
            inputs.difference_update(keys)
        _merge(self.definitions, {self.name: {"params": self.params, "body": body, "result": encode(statements[-1].value)}})
        if original is not None:
            update_wrapper(self, original, updated=())

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self.original is not None and not any(isinstance(x, Expr) for x in (*args, *kwargs.values())):
            return self.original(*args, **kwargs)
        if kwargs or len(args) != len(self.params):
            raise TypeError(f"{self.name} expects {len(self.params)} positional arguments")
        return T._then(_Call(self.name, args, self.definitions))


def fn(function: Callable[..., Any]) -> _Function:
    """Use a source-backed numeric function in Python and in portable schemas.

    Examples:
        >>> from oxide_parse import fn
        >>> callable(fn)
        True
    """
    try:
        source = textwrap.dedent(inspect.getsource(function))
    except (OSError, TypeError) as exc:
        raise ValueError("@fn needs readable Python source, define the function in a .py file") from exc
    node = ast.parse(source).body[0]
    if not isinstance(node, ast.FunctionDef):
        raise ValueError("@fn expects a function definition")
    refs = inspect.getclosurevars(function)
    return _Function(node, {**refs.globals, **refs.nonlocals}, function)


def _definitions(defs: dict) -> str:
    """Render only whitelisted operations, validating identifiers before interpolation."""
    if not isinstance(defs, dict) or not 1 <= len(defs) <= 64:
        raise ValueError("expected 1..64 portable function definitions")
    output: List[str] = []
    active: set[str] = set()
    done: set[str] = set()

    def emit(name: str) -> None:
        name = _identifier(name)
        if name in done:
            return
        if name in active or name not in defs:
            raise ValueError(f"recursive or missing function {name!r}")
        active.add(name)
        spec = defs[name]
        if not isinstance(spec, dict) or set(spec) != {"params", "body", "result"}:
            raise ValueError(f"invalid function definition for {name}")
        if not isinstance(spec["params"], list) or not isinstance(spec["body"], list):
            raise ValueError(f"invalid function parameters or body for {name}")
        params = [_identifier(p) for p in spec["params"]]
        known = set(params)
        inputs = set(params)
        if not 1 <= len(params) <= 32 or len(known) != len(params):
            raise ValueError(f"invalid function parameters for {name}")

        def render(x: Any) -> str:
            if type(x) in (int, float) and math.isfinite(x):
                return repr(x)
            if isinstance(x, str) and x in known:
                return x
            if not isinstance(x, list) or not x or not isinstance(x[0], str):
                raise ValueError(f"invalid function expression {x!r}")
            op = x[0]
            args = [render(a) for a in x[1:]]
            if op == "tuple" and len(args) >= 2:
                return "(" + ", ".join(args) + ")"
            if op in ("pos", "neg") and len(args) == 1:
                return "(" + ("+" if op == "pos" else "-") + args[0] + ")"
            if (op in _BIN.values() or op in _CMP.values() or op in ("and", "or")) and len(args) == 2:
                return f"({args[0]} {op} {args[1]})"
            if op == "if" and len(args) == 3:
                return f"({args[1]} if {args[0]} else {args[2]})"
            if op == "int_strict" or (op == "int" and len(args) != 1):
                if (len(args) != 2 or not isinstance(x[1], str) or x[1] not in inputs
                        or type(x[2]) is not int or not 2 <= x[2] <= 36
                        or (op == "int_strict" and x[2] != 16)):
                    raise ValueError("int expects an input parameter and constant base 2..36")
            if op == "int" and len(args) == 2 and x[2] == 16:
                return f"int({args[0]}.removeprefix('#'), 16)"
            if op == "int_strict" and len(args) == 2 and x[2] == 16:
                return f"int({args[0]}, 16)"
            if op.startswith("@"):
                op = _identifier(op[1:])
                emit(op)
                if op in known:
                    raise ValueError(f"shadowed function {op}")
            elif op in _MATH:
                op = "math." + op
            elif op not in _BUILTINS:
                raise ValueError(f"unknown numeric operation {op!r}")
            return f"{op}({', '.join(args)})"

        lines = ["@fn", f"def {name}({', '.join(params)}):"]
        for assignment in spec["body"]:
            if not isinstance(assignment, list) or len(assignment) != 2:
                raise ValueError(f"invalid assignment in {name}")
            names, expr = assignment
            if not isinstance(names, list) or not 1 <= len(names) <= 32:
                raise ValueError(f"invalid assignment targets in {name}")
            keys = [_identifier(k) for k in names]
            lines.append(f"    {', '.join(keys)} = {render(expr)}")
            known.update(keys)
            inputs.difference_update(keys)
        lines.append("    return " + render(spec["result"]))
        output.append("\n".join(lines))
        done.add(name)
        active.remove(name)

    for key in defs:
        emit(key)
    return "\n\n".join(output)
