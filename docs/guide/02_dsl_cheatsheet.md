# DSL Cheatsheet (`T`)

Everything you can write in a schema on one page. Full signatures live in [reference/python_api.md](../reference/python_api.md).

```python
from oxide_parse import T, compile, follow, paginate, if_, coalesce
```

## Reading Pipelines

`T` represents the current node or value. `T.css(".card").css("h2").text()` reads left to right: find cards, find headings inside them, read the text. Before `compile()`, a `T` chain only records operations without touching any document.

Four core rules:

- `.text()`, `.attr()`, and `.html()` on a node list read the **first** node. To collect every match, use `.map(...)`.
- When a step finds nothing, `None` flows down the rest of the pipeline without raising. `.default(x)` supplies a fallback; `.required()` turns `None` into an error.
- Arguments to `default`, `if_`, `coalesce`, `eq`, etc. are evaluated against the **current context** (the card inside `map`), not against the left-hand value.
- Never use Python `and`/`or`/`not`/`if` inside schemas (`bool(expr)` raises `TypeError`). Use `&`, `|`, `~`, and `if_()`.

## Navigation

| Task | Expression |
|---|---|
| All CSS matches | `T.css("a.item")` |
| XPath 1.0 | `T.xpath("//h1")` (DOM engines only) |
| First / last match | `.first()`, `.last()` |
| By index | `T.css("li")[0]`, `.at(1)` (or `.last()` for the final item) |
| Slices | `T[1:]`, `T[:5]`, `.slice(1, 4)`, `.rest()` (everything after first) |
| Tree traversal | `.parent()`, `.children()`, `.root()` |
| JSON key | `T["props"]["items"]`, `.key("props")` |
| Direct children of card | `T.css(":scope > .title")` |

```python
html = "<ul><li>1</li><li>2</li><li>3</li><li>4</li></ul>"
schema = {
    "middle": T.css("li").slice(1, 3).map(T.text()),
    "last": T.css("li")[-1:].map(T.text()),
}
print(compile(schema, backend="auto").extract(html))
```

```text
{'middle': ['2', '3'], 'last': ['4']}
```

## Extraction

| Task | Expression |
|---|---|
| Text | `.text()` (`<script>`/`<style>` descendants skipped automatically) |
| Joined & trimmed text | `.text(" ", strip=True)` |
| Excluding subtrees | `.text(" ", strip=True, without=".ad, .share")` |
| `<br>` as newline | `.text(" ", strip=True, br="\n")` |
| Attribute | `.attr("href")` |
| Attribute presence | `.has_attr("disabled")` (handles valueless flags like `<button disabled>`) |
| HTML | `.html()`, `.inner_html()` |
| Markdown | `.markdown(without=".ad")` (DOM engines) |
| Prompt-sized skeleton | `.distill(max_chars=8000)` |
| Item index in `map` | `T.index()` |
| Count / presence | `.count()`, `.exists()` |
| Metadata value | `T.meta("title")` |

```python
html = '<div class="d">Screen: OLED<br>Refresh: 120 Hz<span class="ad">promo</span></div>'
schema = {"spec": T.css(".d").text(" ", strip=True, br="\n", without=".ad")}
print(compile(schema, backend="auto").extract(html))
```

```text
{'spec': 'Screen: OLED\nRefresh: 120 Hz'}
```

## Strings & Types

| Task | Expression |
|---|---|
| Trim & case | `.strip()`, `.lower()`, `.upper()` |
| Replace | `.replace("old", "new")` |
| Split / join | `.split(",")`, `.join(", ")` |
| Regex | `.regex(r"(\d+)", 1)`, `.regex_all(r"\d+")` |
| Numbers | `.int()`, `.float()` |
| Booleans | `.bool()` |
| Resolve relative URL | `.url()` or `.url("https://base/")` |

`.int()` and `.float()` handle currency symbols and localized separators out of the box: `"$1,299.50"` -> `1299.5`, `"19,99 €"` -> `19.99`, `"12 990 ₽"` -> `12990`, `"1.299,50"` -> `1299.5`. A single comma followed by three digits (`1,299`) is treated as a thousands separator unless the integer part is `0` or longer than three digits, and `"Model-3"` does not read `-3`. If no number appears in the text, conversion raises an extraction error rather than returning `None`.

## Calculations on extracted values

Use `math:eval(...)` inside `xpath()` to calculate a discounted total. Rust compiles the formula once per plan. It works on extracted values in all engines, including JSON and stream. The saved plan uses the existing XPath string format.

```python
html = '<li data-qty="3">$10</li><li data-qty="2">$5</li>'
rows = T.css("li").map({"price": T.text().float(), "qty": T.attr("data-qty").int()})
amounts = rows.map(T.xpath("math:eval(price * qty * 0.8)"))
plan = compile({"total": amounts.xpath("math:eval(sum(.))")}, backend="stream")
print(plan.extract(html))  # {'total': 32.0}
```

Use `.` for the current value and a bare name for a record field. Convert text with `.int()` or `.float()` first.

- Numbers use `f64`. Operators are `+`, `-`, `*`, `div`, `mod`. Space subtraction as `a - b` because `a-b` is a field name.
- Functions include `abs`, `sqrt`, `pow(x, y)`, `round`, `floor` and `ceiling`. List functions take a field or `.`. Use `sum`, `min`, `max`, `mean`, `stddev` (population) or `count` (all items).
- Missing inputs, nonnumeric operands, division by zero and nonfinite results yield `None`. Use `.default()` or `.required()` as usual. For empty lists only `sum` and `count` return zero.
- The complete `math:eval(...)` call is limited to 4096 bytes. Each expression may use up to 125 tokens plus the three wrapper tokens. Up to 32 local assignments are allowed.

### Portable formulas and outer values

`T.let_(bindings, body)` evaluates named values once per invocation in insertion order. Use `T.var("target")` in the DSL or `$target` in a formula. The body and bindings start from the same input. The nearest binding wins in nested scopes. A binding stores a value, so read an attribute or text before binding a DOM node. Keep the bindings in order when saving a schema.

```python
schema = T.let_(
    {"target": T["budget"]},
    T["offers"].min_by(T.calc("let d = price - $target; d * d"), unique=True)["id"],
)
data = {"budget": 10, "offers": [{"id": "A", "price": 4}, {"id": "B", "price": 11}]}
assert compile(schema, backend="json").extract(data) == "B"
```

`T.calc(src)` and `T.xpath("math:eval(...)")` use the same Rust evaluator. Use `.` for the input, a bare name for a numeric field or local. In `calc`, `a-b` means subtraction. It accepts `+1.5e-3`, an optional trailing `;` and short-circuit `and` and `or`. In `math:eval`, an unspaced hyphen remains part of a field name. Comparisons return 1 or 0. Only the chosen branch of `if(test, yes, no)` runs. Invalid numeric results return `None`.

- Integer operations include `parse_int(text, base)` for bases 2–36, `shl`, `shr`, `bitand`, `bitor`, `bitxor`, `idiv` (floor division) and `mod` (remainder). Base 16 accepts `#` and `0x` prefixes. Keep integers within 53 bits.
- Math includes `cbrt`, `hypot`, `ln`, `exp`, `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`, `clamp` and two-argument `min` and `max`.
- In `stream`, use these operations on captured values. For DOM selections inside `let_`, use `auto`, `lite` or `scraper`. Bind inside the child schema for `follow` or `paginate`. The example `examples/09_portable_oklab.py` saves a color-matching plan that runs without the author's Python helper.

### Portable numeric functions

Define the function in a `.py` file so `@fn` can read its source. Ordinary arguments run the Python function. Passing a DSL expression stores the function in the schema and runs it in Rust.

```text
from oxide_parse import T, compile, fn

@fn
def distance(price, budget):
    d = price - budget
    return d * d

key = distance(T["price"], T.root()["budget"])
plan = compile(T["offers"].min_by(key)["id"], backend="json")
assert plan.extract({"budget": 9, "offers": [{"id": "A", "price": 8}]}) == "A"
```

Equivalently, use `T["price"].pipe(distance, T.root()["budget"])`. Supported constructs include positional parameters, assignments, tuple unpacking, arithmetic, comparisons, conditional expressions, `int(x, 16)`, selected `math` functions and calls to other `@fn` functions. Loops, recursion and arbitrary Python calls are forbidden. During extraction numbers use `f64`, invalid results give `None` and tuples become lists. Pure computations over root values and constants can be reused within a document. See `plan.explain()`.

### External functions

For calculations outside the `@fn` subset, register a synchronous function in your application. The schema stores its name and arguments. Register it again before loading the schema in another process. Pass only JSON-compatible values. In a threaded batch the function must support concurrent calls.

```python
from oxide_parse import T, compile, udf, unregister

@udf("shop:normalize")
def normalize(value, separator):
    return separator.join(value.casefold().split())

try:
    schema = T.css("b").map(T.text().call("shop:normalize", "-"))
    plan = compile({"items": schema}, backend="stream")
    assert plan.extract("<b>Red  Apple</b>") == {"items": ["red-apple"]}
finally:
    unregister("shop:normalize")
```

Writing `normalize(T.text(), "-")` produces the same schema. Unknown names fail compilation. Handle exceptions with `map(..., on_error=...)`. Use a single capture and constant parameters in `stream`. For independent DOM selections choose `auto` or a DOM backend. See `examples/native_plugin` for a native accelerator. Calling `load_plugin("demo")` explicitly imports an installed `oxide_parse.plugins` entry point. Native functions take precedence at compilation. `unregister("demo:scale", native_only=True)` restores a registered Python fallback for new plans. Compiled plans keep their original function. Register trusted code only. Any loaded schema can invoke registered functions. Faulty native code can crash the process.

### Sharing a schema with dependencies

`Integration` describes a plugin source. Using `pipe(plugin.call(...))` adds it to the manifest automatically. You can also pass `integrations=[plugin]` to `compile`. The example uses a local function to run offline.

```python
from oxide_parse import Integration, Plan, T, compile, udf, unregister

shop = Integration("github:example/oxide-shop@v1.0")

@udf("shop:scale")
def scale(value, factor):
    return value * factor

try:
    schema = {"price": T.css("b").text().int().pipe(shop.scale, 3)}
    plan = compile(schema, backend="auto")
    restored = Plan.loads(plan.to_json(), backend="auto")
    assert restored.extract("<b>7</b>") == {"price": 21}
finally:
    unregister("shop:scale")
```

The calls `shop.scale(value, 3)`, `value.pipe(shop.scale, 3)` and `value.pipe(shop.call("scale", 3))` produce the same IR. The shorthand `github:example/oxide-shop@v1.0` infers the namespace `shop` by stripping an initial `oxide-` or `plugin-` and replacing remaining hyphens with underscores. To choose the namespace explicitly, use `Integration("shop", git="github:example/price-tools@v1.0")`. For names that collide with attributes such as `name` or `call`, use `shop.call("name", ...)` in a pipe.

For a single-file plugin, put the import of `udf` and the decorated function from the example in `oxide_plugin.py` or `shop.py` at the repository root. Only this file is copied, up to 4 MiB. A repository with a build manifest such as `pyproject.toml` or `Cargo.toml` uses packaged installation instead.

After reviewing the owner and release, set `OXIDE_PARSE_TRUSTED_ORGS` on the author and consumer machines. The author can pin a declarative schema without installing or running the plugin.

```sh
oxide-parse plugins lock schema.py -o schema.json
```

Locking downloads the ZIP into the archive cache and fills missing SHA-256 digests. It preserves existing pins. This first download establishes trust in the archive contents. To change versions, review a new tag and lock it again. A full commit still requires an independently approved digest.

In Python, use `compile(schema, lock=True).dump("schema.json")` or `plan.dump("schema.json", lock=True)`. The latter leaves the original plan unchanged. A locked plan without locally registered functions is for export only. Load the file after sync or use `Plan.load("schema.json", auto_install=True)`. Installation rechecks the digest even for cached archives.

`example/oxide-shop` is a placeholder. Declarative `.py` schemas may use `Integration(...)` and `shop.call(...)`. For a locally installed `oxide_parse.plugins` entry point, the application must first call `load_plugin("shop")`. The schema cannot call `load_plugin`. Both `validate_ir` and `oxide-parse validate` compile with placeholders for declared functions. They never load plugins or confirm availability.

`Plan.load` uses registered functions and ready entries in the trusted local cache. A missing plugin raises `MissingIntegrationError`. Default loading uses no network. Before allowing installation, review the code and list trusted GitHub owners in `OXIDE_PARSE_TRUSTED_ORGS`, separated by commas. Installation and reuse from cache require the `sha256` of the ZIP at `codeload.github.com/<owner>/<repo>/zip/<rev>`. Supply a release tag or a full commit hash. For a full commit, also list the independently verified archive digest in `OXIDE_PARSE_TRUSTED_SHA256` (comma-separated). A digest from the schema alone cannot authenticate its author.

Call `Plan.load("schema.json", auto_install=True)` or use the CLI. The `plugins sync` command builds and imports dependencies without extracting data. Plugins execute with the current user's privileges. Do not enable installation for unreviewed schemas.

```sh
oxide-parse plugins sync schema.json
oxide-parse run schema.json page.html --install-integrations
```

The default cache is `~/.cache/oxide_parse/plugins`. Override it with `OXIDE_PARSE_PLUGIN_CACHE`. Each version loads separately. Use relative imports inside cached packages. The `uv` or `pip` installer does not download third-party dependencies. Prepare build tools, Python dependencies and the local Cargo dependencies first. An entry point can export an ABI v1 capsule, a function, a mapping of functions or a module containing `@udf` functions. For example, both `shop = "shop_plugin"` and `shop = "shop_plugin:scale"` expose `shop:scale` and `shop:offset` when both are declared with `@udf` in that module. Both functions remain available on repeated loads. Each new plan rechecks trust for cached plugins. A missing input skips the call and lets `.default(...)` apply. Builds use `--no-build-isolation`. Install the PEP 517 backend declared in `pyproject.toml` in the target environment first, for example `setuptools`, `hatchling` or `maturin`.

### Installed plugins, private GitHub repositories and package indexes

**Already installed.** A package installed through pip or uv can come from a private Git server over SSH, a package index or a local wheel. Install a package that declares an `oxide_parse.plugins` entry point. Explicitly load its entry point name in the application with `load_plugin("utils")` or pass it to the CLI. Repeat the flag to load several packages.

```sh
uv pip install ./dist/oxide_utils-0.1.0-py3-none-any.whl
oxide-parse run schema.json page.html --plugin utils
```

Use `T.css_one(".price").text().call("utils:parse_price")` without a manifest. Registered functions also take precedence over manifest entries. When all calls resolve locally there is no download or trust-list lookup. Loading a plugin runs code with your permissions. The schema itself cannot request an import by entry point name.

**Private GitHub.** Use the same declaration as for public GitHub, for example `Integration("github:your-org/oxide-utils@v0.1.0")`. Add the reviewed owner to `OXIDE_PARSE_TRUSTED_ORGS` and provide a repository-scoped read token in `OXIDE_PARSE_GITHUB_TOKEN` through your secret manager. Public ZIP downloads keep their existing URLs and hashes. For a private archive the loader retries via the GitHub API. Release assets use their API IDs. The authorization header is removed on redirects.

**PyPI or an internal index.** Set `OXIDE_PARSE_TRUSTED_PACKAGES` to a comma-separated list of reviewed distribution names such as `oxide-utils` on both machines. The default index is PyPI. For an internal repository, configure `OXIDE_PARSE_INDEX_URL` with its HTTPS Simple API root (for example `https://packages.example/simple/`). An optional `OXIDE_PARSE_INDEX_TOKEN` uses Bearer authentication. Setting `OXIDE_PARSE_INDEX_USERNAME` as well selects Basic authentication with the token as password. Keep credentials out of URLs. Internal file links must stay on that host. The loader never falls back to a second index.

```python
from oxide_parse import Integration, T, to_ir

utils = Integration("pypi:oxide-utils==0.1.0")
schema = {"price": utils.parse_price(T.css_one(".price").text())}
assert to_ir(schema)["integrations"]["utils"] == {"pypi": "oxide-utils==0.1.0"}
```

To choose a different entry point name, use `Integration("store", pypi="oxide-utils==0.1.0")`. Save the import, declaration and schema as `schema.py`, omitting the example assertion. Use these commands on the author and consumer machines respectively.

```sh
oxide-parse plugins lock schema.py -o schema.json
oxide-parse plugins sync schema.json
```

Locking accepts exact versions and records SHA-256 hashes for portable wheels, including pure Python wheels. It downloads a wheel to calculate a missing hash. Sync or `Plan.load("schema.json", auto_install=True)` verifies the selected wheel before installation. There is no source build or dependency resolution for index packages. Install dependencies separately. The schema stores neither index URLs nor tokens. Installer subprocesses do not inherit the plugin token variables. Imported plugins run inside your application and can read its environment. Only load reviewed code.

### Creating a plugin and publishing native wheels

Generate a new directory with one of the following commands. The generator refuses to overwrite existing directories.

```sh
oxide-parse plugins init oxide-shop
oxide-parse plugins init oxide-colors --rust
```

The first command creates a README and a single Python file. The second creates a Rust crate, an offline wheel builder, a copy of the ABI sources and license, and a GitHub Actions workflow. The generated crate enables the `python-capsule` feature. Its author writes ordinary Rust functions.

```rust
fn scale(value: i64, factor: i64) -> Result<i64, String> {
    value.checked_mul(factor).ok_or_else(|| "integer overflow".into())
}

oxide_parse_abi::export_plugin!(oxide_colors, {
    "colors:scale" => scale,
});
```

The first parameter receives the current value. The macro supports 1–32 positional parameters, including `&str`, `bool`, `i64`, `f64` and `Option<T>`. A missing pipeline input skips the call. A returned `None` becomes null. Strings can be returned as `String` or `&str`. A returned `Err(String)` is an extraction error. Keep panic unwinding enabled and write thread-safe functions. The macro cannot isolate a faulty native library from your process.

Run `python build_plugin.py` inside the generated Rust project. It writes a local wheel under `dist/` without downloading crates. Update the version in `Cargo.toml` before pushing a matching version tag. The supplied workflow builds CPython abi3 wheels for Windows, macOS and Linux on x86-64 and ARM64, runs an import check and creates a GitHub Release.

Use a regular CPython build and Rust 1.82 or newer. The generated backend stops before invoking Cargo on free-threaded Python. On Linux, keep raw `linux_*` wheels for local use. Run `auditwheel repair` before publication. Locking ignores raw Linux assets and prefers compatible `manylinux` or `musllinux` files. If none match, installation uses the pinned source archive.

Rerunning the workflow replaces same-name wheels in an existing release. If their bytes change, existing pins will reject the new files. Use a new tag for changes and lock again. If the local source ZIP is corrupt, an explicitly requested installation retries the download once and replaces the cached copy only after verifying the original hash.

Wait until the release assets are available, then lock a fresh declaration such as `Integration("github:example/oxide-colors@v0.1.0")`. For tagged projects with a Cargo or Python manifest, locking checks GitHub Release metadata. It records a `wheels` map of complete filenames to `sha256:...` digests alongside the ZIP hash. When GitHub omits a digest the lock command computes it from the asset. Already pinned declarations stay unchanged. Full commit references use source archives only.

During installation the host selects a compatible wheel using Python's ordered platform tags, verifies it and installs it through `uv` or `pip` without a compiler. With no compatible pin it uses the verified source ZIP and the local build toolchain. A wheel download, verification or installation error stops the operation. Review the binaries and their publisher as carefully as the source. A hash establishes consistency with the locked artifact, not how it was built.

### Choose an item by a numeric key

`min_by(key)` and `max_by(key)` return the original item in one pass. Skip null keys and keep the first best match. With `unique=True`, a tie for the winning score returns `None`. An empty collection or all-null keys also give `None`.

```python
html = '<h1>12</h1><li data-price="8">A</li><li data-price="13">B</li>'
target = T.root().css_one("h1").text().int()
distance = (target - T.attr("data-price").int()) ** 2
nearest = T.css("li").min_by(distance, unique=True).text()
assert compile(nearest, backend="lite").extract(html) == "B"
```

`css_one(s)` means `css(s).one()` and requires exactly one match. Pure reads like the target above are cached per document. The candidate price is evaluated for each item. On `stream`, apply `min_by` or `max_by` to records already extracted with `map`.

`.len()` counts Unicode characters, list items or object keys. Missing values stay `None` through `.len()`, `+`, `-`, `*`, `/`, `**`, unary minus and `.abs()`. Numeric keys and arithmetic use finite `f64` values. Convert text first. Invalid types and nonfinite arithmetic results raise an extraction error with the field path.

## Custom Rust algorithms

`rust:call('name')` passes the current value to a Rust function. The built-in `weighted_stats_v1` takes a list of records with numeric `value` and nonnegative `weight`. It returns the weighted mean, population standard deviation and total weight as `mean`, `stddev` and `weight`. An invalid record or zero total weight yields `None`.

```python
from oxide_parse import Plan, T, compile

stats = T["rows"].xpath("rust:call('weighted_stats_v1')")
plan = compile({"average": stats["mean"]}, backend="json")
saved = plan.dumps("json")
restored = Plan.loads(saved, "json", backend="json")
data = {"rows": [{"value": 1, "weight": 1}, {"value": 3, "weight": 3}]}
assert restored.extract(data) == {"average": 2.5}
```

To add your own algorithm, create a dedicated directory of trusted Rust files. Each top-level `.rs` file defines one `pub(super) fn run(input: &crate::Value) -> crate::Value`. Use a file stem of 1–96 ASCII letters, digits or underscores. The stem is the exact, case-sensitive name in the plan. Keep the built-in name reserved. For multiple inputs, extract a record or list first.

See `examples/rust_algorithms/lis_length_v1.rs` for an O(n log n) algorithm that computes the longest strictly increasing subsequence length. From the project root with the virtual environment active, select the directory and rebuild the extension.

```powershell
$env:OXIDE_PARSE_ALGORITHMS_DIR = (Resolve-Path .\examples\rust_algorithms).Path
.\.venv\Scripts\maturin.exe develop --release --features full
```

Use `T["samples"].xpath("rust:call('lis_length_v1')")` with integer samples such as `[3, 1, 2, 2, 5, 4]` to get `3`. Rebuild after changing source files. Cargo reads the absolute path at build time. The same directory must be selected for future builds that need these algorithms.

Only compile trusted code. Functions run natively inside the process, potentially on parallel workers. Keep them deterministic and free of I/O and panics. Return `Value::Null` for invalid data. A null input skips the call. Plans store only the name in an ordinary XPath step. Loading requires a build with that algorithm and fails at compilation if it is unavailable. Give incompatible changes a new name such as `lis_length_v2` and keep the previous file to support older plans.

## Nulls & Fallbacks

| Task | Expression |
|---|---|
| Default value | `.default("—")` |
| Required value | `.required()` |
| Treat blanks/empty as missing | `.non_empty().default("—")` |
| First non-missing alternative | `coalesce(T.attr("title"), T.text())` |

```python
html = "<p></p>"
schema = {
    "price": T.css(".price").text().float(),
    "label": T.css(".label").text().default("—"),
}
print(compile(schema).extract(html))
```

```text
{'price': None, 'label': '—'}
```

## Collections & Logic

| Task | Expression |
|---|---|
| Map items | `.map({...})`, `.map(T.text())` |
| Quarantine bad records | `.map({...}, on_error="skip")` or `"null"` |
| Flatten nested lists | `.flat_map(...)` |
| Filter | `.filter(T.attr("data-on") == "1")` |
| Comparisons | `==`, `!=`, `.contains()`, `.startswith()`, `.endswith()` |
| Boolean logic | `&`, `\|`, `~` |
| Conditional | `if_(cond, then, otherwise)` |

```python
html = '''<ul>
  <li data-on="1" data-hot>A</li>
  <li data-on="0">B</li>
  <li data-on="1" title="Featured">C</li>
</ul>'''
schema = {
    "items": T.css("li").filter(T.attr("data-on") == "1").map({
        "name": T.text(),
        "hot": if_(T.has_attr("data-hot"), "yes", "no"),
        "label": coalesce(T.attr("title"), T.text()),
    }),
}
print(compile(schema).extract(html))
```

```text
{'items': [{'name': 'A', 'hot': 'yes', 'label': 'A'}, {'name': 'C', 'hot': 'no', 'label': 'Featured'}]}
```

## Flat Markup

Pages often dump sections sequentially inside one container: a heading, a few paragraphs, another heading. Without wrapper elements per section, use `group_by`:

```python
html = '''<div class="specs">
  <h3>Display</h3><p>14"</p><p>OLED</p>
  <h3>Memory</h3><p>32 GB</p>
</div>'''
schema = {
    "specs": T.css(".specs").group_by("h3").map({
        "section": T.first().text(),
        "items": T.rest().map(T.text()),
    }),
}
print(compile(schema, backend="auto").extract(html))
```

```text
{'specs': [{'section': 'Display', 'items': ['14"', 'OLED']}, {'section': 'Memory', 'items': ['32 GB']}]}
```

Inside `group_by(...).map(...)`, the current node list is the group itself: `T.first()` is the header and `T.rest()` holds everything after it. If you only need `{"header": ..., "items": [...]}` pairs, `T.css(".specs").sections("h3", items="p")` is even shorter.

For label/value tables, `T.kv("Weight")` finds a `th`/`dt`/`td`/`label`/`strong`/`b`/`span`/`div` matching that label and returns its following sibling element:

```python
html = "<table><tr><th>Weight</th><td>1.1 kg</td></tr></table>"
print(compile({"weight": T.kv("Weight").text().float()}).extract(html))
```

```text
{'weight': 1.1}
```

## Hybrid Data & Sub-queries

More details live in dedicated guides:

| Pattern | Expression | Guide |
|---|---|---|
| JSON inside `<script>` | `T.css("script#__NEXT_DATA__").text().parse_json()["props"]` | [04](04_hybrid_html_json.md) |
| JS variable JSON | `.js_json("window.__STATE__")["cart"]` | [04](04_hybrid_html_json.md) |
| JSON-LD | `T.json_ld("Product")[0]["name"]` | [04](04_hybrid_html_json.md) |
| OpenGraph / Twitter | `T.meta_tags()`, `T.meta_tags(values="first")["og:image"]` | [04](04_hybrid_html_json.md) |
| Self-healing selector | `T.css(".price", adaptive="price")` | [05](05_adaptive_and_repair.md) |
| Linked page sub-query | `follow(request=..., schema=..., meta=...)` | [06](06_follow_and_crawling.md) |
| `next`-page pagination | `paginate(items=..., next=..., max_pages=..., max_items=...)` | [06](06_follow_and_crawling.md) |
