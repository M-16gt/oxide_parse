"""IR to Python DSL source code converter (the inverse of `to_ir`).

Examples:
    >>> from oxide_parse import T, decompile, to_ir
    >>> print(decompile(to_ir({"title": T.css("h1").text().strip()})).strip())
    from oxide_parse import T
    <BLANKLINE>
    schema = {
        'title': T.css('h1').text().strip(),
    }
"""
from __future__ import annotations

import keyword
from typing import Any, Callable

IND = 4
_RENAME = {"if": "if_", "not": "not_", "and": "and_", "or": "or_", "starts_with": "startswith", "ends_with": "endswith"}
_STR_ARG = {"calc", "var", "css", "xpath", "attr", "has_attr", "meta", "key", "at", "split", "join"}
# Operations without arguments (whitelisted because output is executable Python source)
_UNIT_OPS = {
    "text", "own_texts", "doctype", "main_content", "html", "inner_html", "parent", "children", "root", "index", "first", "last", "one", "count", "exists",
    "len", "abs", "required", "non_empty", "strip", "lower", "upper", "int", "float", "bool", "parse_json", "not",
}
_BINARY = {"add": "+", "sub": "-", "mul": "*", "div": "/", "pow": "**", "rsub": "-", "rdiv": "/", "rpow": "**"}
_EXPR_ARG = {"map", "flat_map", "filter", "default", "eq", "ne", "contains", "starts_with", "ends_with", "and", "or"}


def expr_to_code(e: dict, lvl: int = 0) -> str:
    """Format a single IR expression node as a Python DSL expression string.

    Args:
        e: IR node dictionary (`{"pipe": ...}`, `{"object": ...}`, `{"list": ...}`, or `{"lit": ...}`).
        lvl: Current indentation nesting level (used internally for multi-line objects/lists).

    Returns:
        Python expression source code representing `e`.

    Raises:
        ValueError: If an unknown IR node kind or operation name is encountered.

    Examples:
        >>> from oxide_parse.decompile import expr_to_code
        >>> expr_to_code({"pipe": [{"css": "h1"}, "text", "strip"]})
        "T.css('h1').text().strip()"
    """
    return _render(e, lvl, None)


class _Prefixes:
    """Intern steps by parent, counting each chain once per occurrence."""

    def __init__(self, target: str) -> None:
        self.edges: dict[tuple[int, str], int] = {}
        self.counts = [0]
        self.shared: set[int] = set()
        self.names: dict[int, str] = {}
        self.used = {target, "T"}
        self.functions: set[str] = set()
        self.external = False
        self.call_name = "call"
        self.serial: dict[str, int] = {}
        self.bindings: list[str] = []
        self.collect = True

    def finish(self) -> None:
        self.collect = False
        self.shared = {i for i, count in enumerate(self.counts) if count > 1}
        # Skip shorter names if every use continues through the same step.
        for (parent, _), child in self.edges.items():
            if self.counts[parent] == self.counts[child]:
                self.shared.discard(parent)

    def pipe(self, steps: list[str], lvl: int) -> str:
        node = 0
        base = "T"
        start = 0
        for i, step in enumerate(steps, 1):
            if "\n" in step:
                break
            if self.collect:
                node = self.edges.setdefault((node, step), len(self.counts))
                if node == len(self.counts):
                    self.counts.append(0)
                self.counts[node] += 1
                continue
            node = self.edges.get((node, step), 0)
            if not node:
                break
            if node not in self.shared or (i < 3 and sum(map(len, steps[:i])) < 36):
                continue
            if node not in self.names:
                stem = "scripts" if steps[0] == ".css('script')" else "expr"
                label = stem
                while label in self.used:
                    self.serial[stem] = self.serial.get(stem, 1) + 1
                    label = f"{stem}_{self.serial[stem]}"
                self.used.add(label)
                self.names[node] = label
                self.bindings.append(f"{label} = {base}" + "".join(steps[start:i]))
            base, start = self.names[node], i

        rest = steps[start:]
        code = base + "".join(rest)
        if not self.collect and len(code) + IND * lvl > 88 and len(rest) > 1 and "\n" not in code:
            pad = " " * IND * lvl
            sep = "\n" + pad + " " * IND
            return "(" + sep + sep.join([base, *rest]) + "\n" + pad + ")"
        return code


def _render(e: dict, lvl: int, shared: _Prefixes | None) -> str:
    def render(child: dict, level: int) -> str:
        return _render(child, level, shared)

    ((kind, val),) = e.items()
    pad = " " * (IND * (lvl + 1))
    end = " " * (IND * lvl)
    if kind == "lit":
        return repr(val)
    if kind == "object":
        if not val:
            return "{}"
        body = ",\n".join(f"{pad}{k!r}: {render(v, lvl + 1)}" for k, v in val.items())
        return "{\n" + body + ",\n" + end + "}"
    if kind == "list":
        if not val:
            return "[]"
        body = ",\n".join(f"{pad}{render(v, lvl + 1)}" for v in val)
        return "[\n" + body + ",\n" + end + "]"
    if kind == "pipe":
        steps: list[str] = []
        base = ""

        def chain() -> str:
            if base or shared is None:
                return (base or "T") + "".join(steps)
            return shared.pipe(steps, lvl)

        i = 0
        while i < len(val):
            op = val[i]
            i += 1
            if isinstance(op, dict) and set(op) == {"call"}:
                from .functions import _identifier

                if i != 1:
                    raise ValueError("call must start a pipeline")
                name = op["call"]["fn"]
                args = ", ".join(render(a, lvl) for a in op["call"]["args"])
                if isinstance(name, str) and ":" in name:
                    from .extensions import _name

                    if shared is not None:
                        shared.external = True
                        shared.used.add(shared.call_name)
                    symbol = shared.call_name if shared else "call"
                    base = f"{symbol}({_name(name)!r}, {args})"
                else:
                    name = _identifier(name)
                    if shared is not None and name not in shared.functions:
                        raise ValueError(f"undefined portable function {name!r}")
                    base = f"{name}({args})"
            elif op == "neg":
                base = f"(-{chain()})"
                steps.clear()
            elif isinstance(op, dict) and len(op) == 1 and next(iter(op)) in _BINARY:
                ((name, operand),) = op.items()
                left, right = chain(), render(operand, lvl)
                if name.startswith("r"):
                    left, right = right, left
                    if name == "rpow" and left.startswith("-"):
                        left = f"({left})"
                base = f"({left} {_BINARY[name]} {right})"
                steps.clear()
            elif isinstance(op, dict) and set(op) == {"css"} and i < len(val) and val[i] == "one":
                steps.append(f".css_one({op['css']!r})")
                i += 1
            else:
                steps.append(_op(op, lvl, render))
        return chain()
    raise ValueError(f"unknown IR node {kind!r}")


# Only these keyword names can be emitted into executable Python.
_OPTIONS: dict[str, dict[str, Any]] = {
    "js_string": {"var": None, "max_bytes": None},
    "base64_decode": {"encoding": "utf-8", "urlsafe": False, "padding": None, "max_bytes": None, "on_error": "raise"},
    "parse_data_uri": {"encoding": None, "verify_format": False, "max_bytes": None},
    "url_decode": {"mode": "url", "encoding": "utf-8", "max_bytes": None},
    "hex_decode": {"encoding": "utf-8", "max_bytes": None},
    "decode_jwt_unverified": {"max_bytes": None},
    "visible": {"mode": "static", "include_unknown": False},
    "visibility": {"mode": "static"},
    "json_ld": {"schema_type": None, "resolve_refs": False},
    "microdata": {"schema_type": None},
    "next_flight": {"key": None},
    "price": {"decimal": None, "currency": None},
    "parse_srcset": {"pick": None, "min_width": None, "min_density": None},
    "markdown": {"without": None},
    "table": {"mode": "records", "strip": True, "header_sep": " / "},
    "comments": {"deep": True},
    "repeated": {"min_items": 3, "similarity": 0.85},
    "text_opts": {"sep": "", "strip": False, "without": None, "br": None},
}


def _op(o: Any, lvl: int, render: Callable[[dict, int], str]) -> str:
    if isinstance(o, str):
        if o not in _UNIT_OPS:
            raise ValueError(f"unknown operation {o!r}")
        return f".{_RENAME.get(o, o)}()"
    ((name, arg),) = o.items()
    m = _RENAME.get(name, name)
    if name in _STR_ARG:
        return f".{m}({arg!r})"
    if name in _EXPR_ARG:
        return f".{m}({render(arg, lvl)})"
    if name == "let":
        bindings = render({"object": arg["bindings"]}, lvl)
        return f".let_({bindings}, {render(arg['body'], lvl)})"
    if name in ("min_by", "max_by"):
        unique = ", unique=True" if arg.get("unique") else ""
        return f".{name}({render(arg['key'], lvl)}{unique})"
    if name == "unique":
        parts = []
        if arg.get("by") is not None:
            parts.append(render(arg["by"], lvl))
        if arg.get("keep") is not None and arg.get("keep") != "first":
            parts.append(f"keep={arg['keep']!r}")
        return ".unique(" + ", ".join(parts) + ")"
    if name in _OPTIONS:
        parts = [f"{key}={arg[key]!r}" for key, default in _OPTIONS[name].items()
                 if arg.get(key) is not None and arg[key] != default]
        method = name
        if name == "text_opts":
            method = "own_text" if arg.get("deep") is False else "text"
        return f".{method}(" + ", ".join(parts) + ")"
    if name == "map_opts":
        return f".map({render(arg['body'], lvl)}, on_error={arg.get('on_error', 'raise')!r})"
    if name == "resolve_url":
        parts = []
        if arg.get("base") is not None:
            parts.append(render(arg["base"], lvl))
        if arg.get("schemes") is not None:
            parts.append(f"schemes={arg['schemes']!r}")
        return ".url(" + ", ".join(parts) + ")"
    if name == "js_json":
        return f".js_json({arg['var']!r})" if arg.get("var") is not None else ".js_json()"
    if name == "style":
        return f".style({arg['name']!r})" if arg.get("name") is not None else ".style()"
    if name in ("sections", "group_by"):
        extra = f", items={arg['items']!r}" if arg.get("items") is not None else ""
        return f".{name}({arg['header']!r}{extra})"
    if name == "distill":
        return f".distill({arg.get('keep', 2)}, {arg.get('max_text', 80)}, {arg.get('max_chars', 20000)})"
    if name == "slice":
        a, b = arg.get("start"), arg.get("stop")
        if b is None and a == 1:
            return ".rest()"
        return f".slice({a!r}, {b!r})"
    if name == "meta_tags":
        extra = f", values={arg['values']!r}" if arg.get("values") else ""
        return f".meta_tags({arg.get('prefixes', [])!r}{extra})"
    if name == "adaptive":
        parts = [repr(arg["css"]), f"adaptive={arg['key']!r}"]
        if arg.get("threshold") is not None:
            parts.append(f"threshold={arg['threshold']!r}")
        if arg.get("list") is not None:
            parts.append(f"list={arg['list']!r}")
        if arg.get("mode") is not None and arg.get("mode") != "missing":
            parts.append(f"mode={arg['mode']!r}")
        if arg.get("role") is not None:
            parts.append(f"role={arg['role']!r}")
        if arg.get("sample_rate") is not None:
            parts.append(f"sample_rate={arg['sample_rate']!r}")
        return ".css(" + ", ".join(parts) + ")"
    if name == "replace":
        return f".replace({arg['from']!r}, {arg['to']!r})"
    if name in ("regex", "regex_all"):
        g = arg.get("group", 0)
        return f".{name}({arg['pattern']!r})" if g == 0 else f".{name}({arg['pattern']!r}, {g})"
    if name == "coalesce":
        parts = [render(a, lvl + 1) for a in arg]
        compact = ".coalesce(" + ", ".join(parts) + ")"
        if len(compact) + lvl * IND <= 80 and "\n" not in compact:
            return compact
        pad = " " * IND * lvl
        sep = "\n" + pad + " " * IND
        return ".coalesce(" + sep + ("," + sep).join(parts) + ",\n" + pad + ")"
    if name == "if":
        return f".if_({render(arg['cond'], lvl)}, {render(arg['then'], lvl)}, {render(arg['otherwise'], lvl)})"
    if name == "link_header":
        rel = arg.get("rel")
        return ".link_header()" if rel == "next" else f".link_header({rel!r})"
    if name == "js_call":
        parts = []
        if arg.get("name") is not None:
            parts.append(repr(arg["name"]))
        if arg.get("strict"):
            parts.append("strict=True")
        call_code = ".js_call(" + ", ".join(parts) + ")"
        if arg.get("arg") is not None:
            return call_code + f".arg({arg['arg']!r})"
        return call_code
    if name == "parse_html":
        if isinstance(arg, dict) and "schema" in arg:
            parts = [render(arg["schema"], lvl)]
            if arg.get("fragment") is not None:
                parts.append(f"fragment={arg['fragment']!r}")
            return ".parse_html(" + ", ".join(parts) + ")"
        return f".parse_html({render(arg, lvl)})"
    if name == "follow":
        parts = [f"request={render(arg['request'], lvl)}", f"schema={render(arg['schema'], lvl)}"]
        if arg.get("meta") is not None:
            parts.append(f"meta={render(arg['meta'], lvl)}")
        if arg.get("format") is not None:
            parts.append(f"format={arg['format']!r}")
        if arg.get("on_error") is not None and arg.get("on_error") != "raise":
            parts.append(f"on_error={arg['on_error']!r}")
        return ".follow(" + ", ".join(parts) + ")"
    if name == "paginate":
        parts = [f"items={render(arg['items'], lvl)}", f"next={render(arg['next'], lvl)}"]
        if arg.get("max_pages") is not None:
            parts.append(f"max_pages={arg['max_pages']!r}")
        if arg.get("max_items") is not None:
            parts.append(f"max_items={arg['max_items']!r}")
        if arg.get("meta") is not None:
            parts.append(f"meta={render(arg['meta'], lvl)}")
        if arg.get("unique_by") is not None:
            parts.append(f"unique_by={render(arg['unique_by'], lvl)}")
        if arg.get("keep") is not None and arg.get("keep") != "first":
            parts.append(f"keep={arg['keep']!r}")
        if arg.get("on_error") is not None and arg.get("on_error") != "raise":
            parts.append(f"on_error={arg['on_error']!r}")
        return ".paginate(" + ", ".join(parts) + ")"
    raise ValueError(f"unknown op {name!r}")


def decompile(ir: dict, name: str = "schema") -> str:
    """Return runnable Python source code that rebuilds `ir` using the `T` DSL.

    Args:
        ir: Serialized schema dictionary produced by `to_ir()` or `Plan.ir`.
        name: Variable name bound to the schema in generated code.

    Returns:
        Python module snippet defining `name` with `from oxide_parse import T`.

    Raises:
        ValueError: If `name` is not a valid Python identifier or `ir` contains unknown ops.

    Examples:
        >>> from oxide_parse import T, decompile, to_ir
        >>> code = decompile(to_ir({"n": T.css("b").text().int()}), name="my_schema")
        >>> "my_schema = " in code
        True
    """
    if not name.isidentifier() or keyword.iskeyword(name):
        raise ValueError(f"target variable name must be a valid Python identifier, got {name!r}")
    from .integrations import _unwrap

    ir, plugins = _unwrap(ir)
    header = "from oxide_parse import T"
    shared = _Prefixes(name)
    if set(ir) == {"defs", "schema"}:
        from .functions import _definitions

        shared.functions.update(ir["defs"])
        shared.used.update(shared.functions)
        definitions = _definitions(ir["defs"])
        imports = "import math\n" if "math." in definitions else ""
        header = imports + "from oxide_parse import T, fn\n\n" + definitions
        ir = ir["schema"]
    while shared.call_name in shared.used:
        shared.call_name += "_"
    body = _render(ir, 0, shared)
    if shared.external:
        symbol = "call" if shared.call_name == "call" else f"call as {shared.call_name}"
        header = header.replace("from oxide_parse import T", f"from oxide_parse import T, {symbol}", 1)
    shared.finish()
    if shared.shared or any(len(line) > 88 for line in body.splitlines()):
        body = _render(ir, 0, shared)
    bindings = "\n".join(shared.bindings)
    if bindings:
        bindings += "\n\n"
    if plugins:
        symbol = "with_integrations"
        while symbol in shared.used:
            symbol += "_"
        imported = symbol if symbol == "with_integrations" else f"with_integrations as {symbol}"
        header = header.replace("from oxide_parse import T", f"from oxide_parse import T, {imported}", 1)
        manifest = {item.name: item._spec() for item in plugins}
        body = f"{symbol}({body}, {manifest!r})"
    return f"{header}\n\n{bindings}{name} = {body}\n"
