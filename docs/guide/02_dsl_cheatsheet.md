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
- The full expression is limited to 4096 bytes and 128 tokens. Invalid syntax and unknown functions fail at compile time.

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
