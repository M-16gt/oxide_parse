# oxide_parse

[![PyPI](https://img.shields.io/badge/PyPI-0.9.1.10-blue)](https://pypi.org/project/oxide-parse/0.9.1.10/)
[![Docs](https://img.shields.io/badge/docs-GitHub%20Pages-teal)](https://m-16gt.github.io/oxide_parse/)
[![CI](https://github.com/M-16gt/oxide_parse/actions/workflows/ci.yml/badge.svg)](https://github.com/M-16gt/oxide_parse/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

English | [Russian](README.ru.md)

Declarative HTML and JSON extraction engine in Rust with a Python API: you describe a schema with `T`, compile it to a JSON-serializable IR, and run it in a single streaming pass or over a DOM.

Three things that set it apart:
- **Streaming engine (`stream`) without a DOM:** common schemas (catalogs, metadata, embedded JSON) run in a single pass over bytes, keeping only the open tag stack and extracted values in memory.
- **Schema as serializable IR:** save any plan to JSON or YAML (`to_json()`) and turn it back into plain Python (`to_python()`).
- **Zero-IO `Session`:** the core never performs network requests or LLM calls — it yields URLs (`follow`, `paginate`) and broken selectors (`adaptive` + `repair_batch`) to your sync or async code.

## Installation

Upgrading from an incorrectly numbered 9.x release? Use the exact version below and replace any 9.x constraints in your dependency files.

```bash
python -m pip install "oxide-parse==0.9.1.10"
```

From source (Rust 1.82+ and Python 3.9+):

```bash
uv sync && uv run maturin develop --release --features full
```

## Quick Example

```python
from oxide_parse import T, compile

html = """
<html><body>
  <h1>Laptops</h1>
  <script id="__NEXT_DATA__" type="application/json">{"currency": "USD"}</script>
  <div class="card"><h2>ThinkPad X1</h2><span class="price">$1,299.50</span></div>
  <div class="card"><h2>Broken</h2><span class="price">out of stock</span></div>
</body></html>
"""

schema = {
    "title": T.css("h1").text(),
    "currency": T.css("script#__NEXT_DATA__").text().parse_json()["currency"],
    "items": T.css(".card").map({
        "name": T.css("h2").text(),
        "price": T.css(".price").text().float(),
    }, on_error="skip"),
}

plan = compile(schema, backend="auto")
data = plan.extract_detailed(html)
print(plan.engine, data.data, data.errors, sep="\n")
```

```text
stream
{'title': 'Laptops', 'currency': 'USD', 'items': [{'name': 'ThinkPad X1', 'price': 1299.5}]}
[{'path': '$.items[1].price', 'message': 'float: no number in "out of stock"'}]
```

## Choosing an Engine

| `backend=` | Kind | When to use | DOM | XPath | `:scope` | `adaptive` |
|---|---|---|---|---|---|---|
| `auto` | automatic | almost always (`stream`, falls back to DOM when needed) | as needed | yes | yes | yes |
| `stream` | streaming | catalogs, `<head>` metadata, large pages | no | no | yes | no |
| `lite` | arena DOM | complex CSS, `:contains()`, XPath, `distill()` | yes | yes | yes | yes |
| `scraper` | html5ever DOM | malformed HTML needing exact HTML5 tree rules | yes | yes | no | yes |
| `json` | data | same schemas over JSON documents | no | no | no | no |
| `xml` | XML DOM | XML documents and XPath selectors | yes | yes | no | no |

## Highlights

**Hybrid HTML + JSON** (`__NEXT_DATA__`, JS state, JSON-LD, OpenGraph):

```python
hy_html = '<head><meta property="og:title" content="X1"></head><script id="s">window.__S__={"n":3}</script>'
hy_schema = {"og": T.meta_tags(values="first")["og:title"], "n": T.css("script#s").text().js_json("window.__S__")["n"]}
print(compile(hy_schema, backend="auto").extract(hy_html))
```

```text
{'og': 'X1', 'n': 3}
```

**Self-healing selectors & Python code patching** (`adaptive` + `extract_or_repair` + `to_python()`):

```python
p_adapt = compile({"price": T.css(".price", adaptive="price").text().float()})
p_adapt.extract('<div id="p1"><span class="price">$100</span></div>')
res = p_adapt.extract_or_repair('<section><div><strong class="cost">$95</strong></div></section>', repair=lambda _: {"price": ".cost"})
print(res.data, res.plan.to_python().splitlines()[-2].strip())
```

```text
{'price': 95.0} 'price': T.css('.cost', adaptive='price').text().float(),
```

**Zero-IO `follow` / `paginate` and Rayon `extract_batch` (GIL released):**

```python
from oxide_parse import follow, paginate

pages = {"https://ex.test/1": "<b>42</b><a class='next' href='/2'>n</a>", "https://ex.test/2": "<b>9</b>"}
f_plan = compile({"vals": follow(T.css("a").attr("href").url(), paginate(T.css("b").map(T.text().int()), T.css("a.next").attr("href").url()))})
print(f_plan.extract('<a href="/1">x</a>', meta={"base_url": "https://ex.test"}, fetch=lambda url, **_: pages[url]))
print(compile({"n": T.css("b").text().int()}, backend="auto").extract_batch(["<b>1</b>", "<b>x</b>"], errors="collect"))
```

```text
{'vals': [42, 9]}
([{'n': 1}, None], [{'index': 1, 'message': 'extraction error at `$.n`: int: no number in "x"'}])
```

**LLM preparation (`distill`, `markdown`) and deterministic migration without an LLM:**

```python
from oxide_parse import distill, markdown, migrate

print(markdown("<article><h1>Title</h1><p class='ad'>Ad</p><p>Text</p></article>", "article", without=".ad"))
print(migrate.from_selector_map_code({"title": "h1::text", "tags": ["li::text"]}).splitlines()[-3].strip())
```

```text
# Title

Text
'title': T.css('h1').text().strip(),
```

## Benchmarks

The author runs Criterion on Windows against saved HTML pages and synthetic catalogs. The report shows 95% confidence intervals and lists early exit as a separate workload. GitHub Actions measures Linux and macOS independently and attaches the data for regression review. [Benchmark methodology and commands](docs/architecture/benchmarks.md)

## Documentation

| Section | Links |
|---|---|
| Docs site | [m-16gt.github.io/oxide_parse](https://m-16gt.github.io/oxide_parse/) · [docs/index.md](docs/index.md) |
| Tutorial & Recipes | [Books to Scrape Tutorial](docs/tutorial/index.md) · [20 Practical Recipes](docs/recipes/index.md) |
| Guides | [Quickstart](docs/guide/01_quickstart.md) · [DSL Cheatsheet](docs/guide/02_dsl_cheatsheet.md) · [Choosing Engine](docs/guide/03_choosing_engine.md) · [HTML + JSON](docs/guide/04_hybrid_html_json.md) · [Adaptive & Repair](docs/guide/05_adaptive_and_repair.md) · [Follow & Pagination](docs/guide/06_follow_and_crawling.md) · [RAG & Migration](docs/guide/07_llm_rag_markdown.md) |
| AI prompts | [Generate Schema](docs/ai/prompt_generate_schema.md) · [Migrate Parser](docs/ai/prompt_migrate.md) · [Self-Healing Repair](docs/ai/prompt_self_healing.md) |
| Reference | [Python API](docs/reference/python_api.md) · [Boundaries](docs/reference/boundaries.md) · [IR Specification](docs/reference/ir_spec.md) · [CSS & XPath](docs/reference/selectors_and_xpath.md) · [CLI](docs/reference/cli.md) |
| Core & tests | [Architecture](docs/architecture/overview.md) · [Conformance](docs/architecture/conformance.md) · [Benchmarks](docs/architecture/benchmarks.md) · [Publishing](docs/architecture/publishing.md) · [Commit Standard](docs/architecture/commit_standard.md) · [Contributing](CONTRIBUTING.md) · [CHANGELOG](CHANGELOG.md) |
| LLM indexes | [llms.txt](llms.txt) · [llms-full.txt](llms-full.txt) · [CLAUDE.md](CLAUDE.md) |

Report bugs in [GitHub Issues](https://github.com/M-16gt/oxide_parse/issues). Use the [security policy](SECURITY.md) to report vulnerabilities privately.
