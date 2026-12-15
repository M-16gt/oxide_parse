# IR Specification (`Expr` and `Op`)

The IR is the JSON/YAML intermediate representation of a schema. `to_ir(schema)` compiles the Python DSL (`T`) into IR, `decompile(ir)` reconstructs Python code from IR, and Rust `Plan::compile` executes IR directly.

Machine-readable JSON Schema (Draft 2020-12): [ir.schema.json](../../python/oxide_parse/ir.schema.json) (also returned by `oxide_parse.ir_schema()`). The single source of truth is [ir_spec.py](../../python/oxide_parse/ir_spec.py), verified against the JSON Schema and Rust AST by `python scripts/gen_ir_schema.py --check`.

## `Expr` Nodes

Every `Expr` node is a JSON object with exactly one of these four keys:

| Kind | Shape | Meaning |
|---|---|---|
| `pipe` | `{"pipe": [op, ...]}` | Sequence of operations evaluated over the current context |
| `object` | `{"object": {"field": expr, ...}}` | Dictionary of named field expressions |
| `list` | `{"list": [expr, ...]}` | List of sub-expressions |
| `lit` | `{"lit": <json_value>}` | Any JSON-compatible literal value |

## `Op` Operations

### Unit Operations (`UNIT_OPS`)

Serialized inside `"pipe"` as plain strings:

- Navigation: `"parent"`, `"children"`, `"root"`, `"first"`, `"last"`, `"one"`.
- Extraction: `"text"`, `"own_texts"`, `"doctype"`, `"main_content"`, `"html"`, `"inner_html"`, `"index"`.
- Collections & nulls: `"count"`, `"len"`, `"exists"`, `"required"`, `"non_empty"`.
- Strings: `"strip"`, `"lower"`, `"upper"`.
- Conversions & logic: `"int"`, `"float"`, `"bool"`, `"parse_json"`, `"not"`.
- `"abs"` and `"neg"` compute the absolute value and unary minus.

`"len"` counts Unicode characters, list items or object keys. It preserves `null`, whereas `"count"` returns zero for `null`. The DSL shorthand `T.css_one("h1")` emits `{"pipe": [{"css": "h1"}, "one"]}` and returns `null` unless exactly one element matches.

### Single-Argument Scalar Operations

Serialized as `{"<name>": arg}`:

| Op | Argument Type | Purpose |
|---|---|---|
| `css` | `str` | CSS selector |
| `calc` | `str` | Compiled numeric formula over the current input, record fields and `$name` bindings |
| `var` | `str` | Read the nearest lexical binding |
| `xpath` | `str` | XPath 1.0 expression |
| `key` | `str` | Object key lookup |
| `attr` | `str` | Attribute lookup |
| `has_attr` | `str` | Attribute presence check |
| `meta` | `str` | Metadata dictionary key lookup |
| `split` | `str` | Split string by delimiter |
| `join` | `str` | Join list by delimiter |
| `at` | `uint` (`int >= 0`) | Zero-based element index (Python `at` also handles negative indices; JSON Schema validates `uint`; use `slice` for general slices) |

*Note:* `python/oxide_parse/ir_spec.py` defines `at` as `uint`.

### Expression Operations

Serialized as `{"<name>": <Expr>}` (or `{"coalesce": [<Expr>, ...]}`):

- `map`, `flat_map`, `filter`
- `default`, `parse_html`
- `eq`, `ne`, `contains`, `starts_with`, `ends_with`
- `and`, `or`
- `coalesce` (`list[Expr]`)
- `add`, `sub`, `mul`, `div`, `pow`
- `rsub`, `rdiv`, `rpow`

The operand expression runs in the same context as the pipeline. For a current value `x`, `{"sub": {"lit": 2}}` computes `x - 2` and `{"rsub": {"lit": 2}}` computes `2 - x`. The same reversal applies to division and exponentiation. Arithmetic propagates `null` and returns integer zero for either sign of zero. XPath preserves signed zero.

### Structured Operations (`STRUCT_OPS`)

Serialized as `{"<name>": {field: value, ...}}`:

| Op | Fields (`*` = required) |
|---|---|
| `slice` | `start?: int \| null`, `stop?: int \| null` |
| `text_opts` | `sep?: str`, `strip?: bool`, `without?: str \| null`, `br?: str \| null`, `deep?: bool \| null` |
| `comments` | `deep?: bool \| null` |
| `table` | `mode?: "records" \| "grid" \| "split" \| null`, `strip?: bool \| null`, `header_sep?: str \| null` |
| `markdown` | `without?: str \| null` |
| `distill` | `keep?: uint \| null`, `max_text?: uint \| null`, `max_chars?: uint \| null` |
| `adaptive` | `css*: str`, `key*: str`, `threshold?: float \| null`, `list?: bool \| null`, `mode?: "missing" \| "verify" \| "sampled" \| "strict" \| null`, `role?: str \| null`, `sample_rate?: posint \| null` |
| `repeated` | `min_items?: posint \| null`, `similarity?: float \| null` |
| `map_opts` | `body*: Expr`, `on_error?: "raise" \| "null" \| "skip"` |
| `resolve_url` | `base?: Expr \| null`, `schemes?: list[str] \| null` |
| `js_json` | `var?: str \| null` |
| `sections` | `header*: str`, `items?: str \| null` |
| `group_by` | `header*: str`, `items?: str \| null` |
| `json_ld` | `schema_type?: str \| null`, `resolve_refs?: bool \| null` |
| `microdata` | `schema_type?: str \| null` |
| `next_flight` | `key?: str \| null` |
| `meta_tags` | `prefixes?: list[str]`, `values?: "auto" \| "first" \| "list" \| null` |
| `replace` | `from*: str`, `to*: str` |
| `regex` | `pattern*: str`, `group?: uint` |
| `regex_all` | `pattern*: str`, `group?: uint` |
| `if` | `cond*: Expr`, `then*: Expr`, `otherwise*: Expr` |
| `let` | `bindings*: object[str, Expr]`, `body*: Expr` |
| `call` | `fn*: str`, `args*: list[Expr]` |
| `min_by` | `key*: Expr`, `unique?: bool` |
| `max_by` | `key*: Expr`, `unique?: bool` |
| `unique` | `by?: Expr \| null`, `keep?: "first" \| "last" \| null` |
| `parse_srcset` | `pick?: "max" \| "min" \| null`, `min_width?: posint \| null`, `min_density?: float \| null` |
| `price` | `decimal?: str \| null`, `currency?: str \| null` |
| `link_header` | `rel?: str \| null` |
| `parse_html` | `<Expr>` or `schema*: Expr`, `fragment?: str \| null` |
| `visibility` | `mode?: "static" \| "browser" \| null` |
| `visible` | `mode?: "static" \| "browser" \| null`, `include_unknown?: bool \| null` |
| `style` | `name?: str \| null` |
| `js_call` | `name?: str \| null`, `arg?: uint \| null`, `strict?: bool \| null` |
| `js_string` | `var?: str \| null`, `max_bytes?: posint \| null` |
| `base64_decode` | `encoding?: str \| null`, `urlsafe?: bool \| null`, `padding?: "strict" \| "optional" \| null`, `max_bytes?: posint \| null`, `on_error?: "raise" \| "null" \| null` |
| `parse_data_uri` | `encoding?: str \| null`, `verify_format?: bool \| null`, `max_bytes?: posint \| null` |
| `url_decode` | `mode?: "url" \| "form" \| null`, `encoding?: str \| null`, `max_bytes?: posint \| null` |
| `hex_decode` | `encoding?: str \| null`, `max_bytes?: posint \| null` |
| `decode_jwt_unverified` | `max_bytes?: posint \| null` |
| `follow` | `request*: Expr`, `meta?: Expr \| null`, `schema*: Expr`, `format?: "html" \| "json" \| "xml" \| null`, `on_error?: "raise" \| "null" \| null` |
| `paginate` | `items*: Expr`, `next*: Expr`, `meta?: Expr \| null`, `max_pages?: posint \| null`, `max_items?: posint \| null`, `unique_by?: Expr \| null`, `keep?: "first" \| "last" \| null`, `on_error?: "raise" \| "stop" \| "null" \| null` |

`let` evaluates its bindings in insertion order, then evaluates `body` against the same input. Each binding can use earlier ones. Preserve key order when serializing dependent bindings. Names match `[A-Za-z_][A-Za-z0-9_]*`. A plan may have up to 64 simultaneously active bindings.

A schema with portable functions uses `{"defs": {...}, "schema": Expr}`. Each name in `defs` maps to `params`, `body` (pairs of target names and an expression) and `result`. Numbers denote constants, strings denote local names and arrays hold an operator followed by arguments, e.g. `["-", "a", "b"]` or `["@square", "x"]`. A `call` starts a pipeline. Recursion is forbidden. Schemas without functions retain their original format.

A qualified `call.fn` such as `shop:scale` names an external function. Each component starts with an ASCII letter and contains ASCII letters, digits or `_`. In `args` the first argument is the input followed by up to 31 parameters. All arguments evaluate in the current record context. External functions do not need `defs`. The application provides the registry. Within `@fn`, `int_strict` with base 16 rejects `#` while legacy base-16 `int` accepts it. `and` and `or` return the selected operand.

A version `1.0` package has three fields, `oxide_ir` (the string `1.0`), `integrations` and `schema`. The `schema` field contains an ordinary expression or a program with `defs`. Each namespace in `integrations` maps to an object with `git`, `rev` and optional `sha256`. Schemas without a manifest keep their existing format. The `sha256` field is mandatory for installation and cache loading. In Rust, `Expr::from_json` and `Expr::from_yaml` (with the `yaml` feature) check version `1.0` and extract the inner schema. Quote the string `"1.0"` in YAML. Serializing the resulting `Expr` omits the manifest. Supply your own registry to `compile_with_extensions` for external functions.

`min_by` and `max_by` evaluate the numeric `key` once per item and return the original item with the lowest or highest score. They skip `null` keys and return `null` if no score remains. By default the first best item wins. With `unique: true`, a tie for the best score yields `null`.

## IR Validation

`oxide_parse.validate_ir(ir, backend="auto") -> list[str]` walks the entire IR tree and collects every issue at once with paths (`$.field[0].op: message`) instead of stopping at the first error. When the native module is loaded, it also checks compilation against `backend` (CSS/XPath syntax and engine compatibility).

CLI equivalents:

```bash
oxide-parse validate schema.json --backend auto
oxide-parse ir-schema
```
