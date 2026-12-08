# `oxide_parse` Documentation

English | [Russian](ru/index.md)

Declarative extraction compiler: write a schema with `T`, inspect it as JSON IR, and run it in streaming (`stream`) or DOM (`lite`, `scraper`, `xml`) mode in Rust. Site: [m-16gt.github.io/oxide_parse](https://m-16gt.github.io/oxide_parse/).

## Input HTML, `T` Schema, Result

```python
--8<-- "examples/home/demo.py"
```

```text
--8<-- "examples/home/demo.out"
```

## Three Ways to Start

| Goal | Go to | What You Get |
|---|---|---|
| **Start from scratch** | [Books to Scrape Tutorial](tutorial/index.md) | 5 progressive lessons from first book card to complete offline/HTTP parser |
| **Find an example** | [Practical Recipes (20 Tasks)](recipes/index.md) | Task search ("missing price", "broken table", "JSON inside HTML", "data after click") with engine & dependency badges |
| **API Reference** | [Python API](reference/python_api.md) · [Boundaries](reference/boundaries.md) | Signatures, IR JSON Schema, CLI, CSS/XPath support matrix, HTTP vs browser scope |

## Documentation Map

### Tutorial (`tutorial/`)

| File | Covers |
|---|---|
| [tutorial/index.md](tutorial/index.md) | Books to Scrape end-to-end roadmap, installation, offline & live execution |
| [01_catalog_cards.md](tutorial/01_catalog_cards.md) | Inspecting HTML cards, full `title` attribute vs truncated text, currency prices |
| [02_category_pagination.md](tutorial/02_category_pagination.md) | Walking categories with `paginate(..., max_pages=2)` and saving JSON |
| [03_book_details.md](tutorial/03_book_details.md) | Chaining `follow()` to detail pages and label-based `T.kv()` lookups |
| [04_real_world_errors.md](tutorial/04_real_world_errors.md) | Handling corrupted prices and missing pages with `on_error="skip"` / `"null"` |
| [05_complete_parser.md](tutorial/05_complete_parser.md) | Complete downloadable parser, JSON IR schema, expected output |

### Practical Recipes (`recipes/`)

| File | Covers |
|---|---|
| [recipes/index.md](recipes/index.md) | Search by symptom/task, HTTP vs browser matrix, complete 20-recipe index |
| [01_cards_tables_and_prices.md](recipes/01_cards_tables_and_prices.md) | Quotes, variants & Crawl4AI migration, `kv`/`group_by`, tables, text, prices, `srcset` |
| [02_json_apis_and_xml.md](recipes/02_json_apis_and_xml.md) | JSON-LD `@id`, `__NEXT_DATA__`/Flight, Open Library API, REST/GraphQL, `parse_html`, Sitemap/RSS |
| [03_javascript_and_browser.md](recipes/03_javascript_and_browser.md) | JS API bypass vs browser HTML, Load More + infinite scroll, `iframe` & open Shadow DOM |
| [04_rag_adaptive_pdf_and_resilience.md](recipes/04_rag_adaptive_pdf_and_resilience.md) | RAG Markdown, `adaptive` redesign survival, binary PDF + OCR hook, partial-failure crawl |

### Guides (`guide/`)

| File | Covers |
|---|---|
| [01_quickstart.md](guide/01_quickstart.md) | Installation, first schema, compiling `Plan`, `on_error`, JSON/Python round-trip |
| [02_dsl_cheatsheet.md](guide/02_dsl_cheatsheet.md) | `T` cheatsheet: navigation, types, null-safety, filters, `group_by`, `kv` |
| [03_choosing_engine.md](guide/03_choosing_engine.md) | `stream` vs `lite` vs `scraper` vs `json` vs `auto`, reading `plan.explain()` |
| [04_hybrid_html_json.md](guide/04_hybrid_html_json.md) | `__NEXT_DATA__`, `window.__STATE__`, JSON-LD, and `<meta>` in one schema |
| [05_adaptive_and_repair.md](guide/05_adaptive_and_repair.md) | Adaptive selectors, fingerprint stores, LLM repair, `to_python()` |
| [06_follow_and_crawling.md](guide/06_follow_and_crawling.md) | `follow`, `paginate`, sync/async drivers, `Session` loop, `extract_batch` |
| [07_llm_rag_markdown.md](guide/07_llm_rag_markdown.md) | `distill()`, `markdown()` for RAG, Crawl4AI and selector-map migration |

### AI Prompts & Ecosystem (`ai/`)

| File | Covers |
|---|---|
| [prompt_generate_schema.md](ai/prompt_generate_schema.md) | System prompt: HTML / `distill()` to an `oxide_parse` schema |
| [prompt_migrate.md](ai/prompt_migrate.md) | Migrating from Crawl4AI, Scrapy/Parsel, BS4, Selectolax, Scrapling |
| [prompt_self_healing.md](ai/prompt_self_healing.md) | System prompt and batch payload for `repair` / `repair_batch` callbacks |

### Reference (`reference/`)

| File | Covers |
|---|---|
| [python_api.md](reference/python_api.md) | `T` methods, `Plan`, `Session`, `Detailed`, `RepairResult`, `migrate`, `prompts` |
| [boundaries.md](reference/boundaries.md) | Extraction vs HTTP transport vs Browser automation responsibilities |
| [ir_spec.md](reference/ir_spec.md) | JSON/YAML IR specification, `validate_ir()`, and [ir.schema.json](../python/oxide_parse/ir.schema.json) |
| [selectors_and_xpath.md](reference/selectors_and_xpath.md) | CSS selector matrix per engine and XPath 1.0 specification |
| [cli.md](reference/cli.md) | `oxide-parse` CLI: `distill`, `markdown`, `run`, `validate`, `decompile`, `migrate`, `prompt` |

### Core Internals & History (`architecture/`, `archive/`)

| File | Covers |
|---|---|
| [architecture/overview.md](architecture/overview.md) | Core layers: Tokenizer -> Events -> Arena/Stream -> Executor -> PyO3 |
| [architecture/conformance.md](architecture/conformance.md) | Conformance suites: html5lib, cascadia, Sizzle, libxml2 |
| [architecture/benchmarks.md](architecture/benchmarks.md) | Benchmark methodology and bottleneck analysis |
| [architecture/publishing.md](architecture/publishing.md) | Cross-platform wheel builds, PyPI publishing, and GitHub Pages docs |
| [architecture/commit_standard.md](architecture/commit_standard.md) | Commit message layout, types, scopes, and verification block rules |
| [CHANGELOG.md](../CHANGELOG.md) | Release history |
| [archive/audit_v7_v8.md](archive/audit_v7_v8.md) | Archived v7-v8 audit notes |
| [archive/roadmap_v7_v8.md](archive/roadmap_v7_v8.md) | Archived v7-v9 roadmap notes |

### LLM Indexes

- [llms.txt](../llms.txt) — compact `<= 4 KiB` index following llmstxt.org.
- [llms-full.txt](../llms-full.txt) — concatenated context bundle (`README.md`, DSL cheatsheet, IR spec, prompts).

## Executable Examples in Docs

Python examples in `README.md`, `docs/index.md`, `docs/tutorial/*.md`, `docs/recipes/*.md`, `docs/reference/boundaries.md`, and `docs/guide/*.md` are executed by `pytest` via [test_docs_examples.py](../tests/test_docs_examples.py):
- every ```` ```python ```` block without `# skip-doctest` runs in order within a file namespace;
- if a ```` ```text ```` block immediately follows a Python block, stdout must match it line for line.
