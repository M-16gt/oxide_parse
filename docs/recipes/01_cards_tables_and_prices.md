# Recipes 1–7: Cards, Tables & Prices

## 1. Quotes, authors, and tags

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Uses nested `.map()` for cards and tags, `.filter()` over the extracted tag list, and `follow()` to enrich matching records from linked author biography pages. Source pattern: [Scrapy Tutorial](https://docs.scrapy.org/en/latest/intro/tutorial.html).

```python
--8<-- "examples/recipes/r01_quotes.py"
```

```text
--8<-- "examples/recipes/r01_quotes.out"
```

## 2. Catalog variants and Crawl4AI migration

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Extracts nested color/size/price variant lists with `oxide_parse` and shows deterministic conversion of existing Crawl4AI CSS and XPath schemas via `migrate.from_crawl4ai`. Reference: [Crawl4AI — extraction without LLM](https://docs.crawl4ai.com/extraction/no-llm-strategies/).

```python
--8<-- "examples/recipes/r02_variants_crawl4ai.py"
```

```text
--8<-- "examples/recipes/r02_variants_crawl4ai.out"
```

## 3. Specs without stable classes

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Looks up specification table values by human label (`T.kv()`) and splits flat sibling elements into groups by heading tag (`T.group_by()`).

```python
--8<-- "examples/recipes/r03_kv_and_groups.py"
```

```text
--8<-- "examples/recipes/r03_kv_and_groups.out"
```

## 4. Broken tables and spans

- **Engine:** `lite` / `scraper` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Handles implicit `<tbody>`, isolates nested tables so inner cells do not leak into the outer grid, and expands `rowspan`/`colspan` identically across `lite` and `scraper`. Reference: [html5lib tables01](../../tests/fixtures/conformance/html5lib-tests/tree-construction/tables01.dat).

```python
--8<-- "examples/recipes/r04_broken_tables.py"
```

```text
--8<-- "examples/recipes/r04_broken_tables.out"
```

## 5. Text with nested tags

- **Engine:** `auto` (`stream`) | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Compares `own_text()`, full `.text()`, and `.text(..., without=".badge, .sr-only")` when inline badges or screen-reader hints pollute headings. Reference: [Python API](../reference/python_api.md).

```python
--8<-- "examples/recipes/r05_nested_text.py"
```

```text
--8<-- "examples/recipes/r05_nested_text.out"
```

## 6. Price in multiple formats

- **Engine:** `auto` (`stream`) | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Parses European spaced comma decimals (`1 299,50 €`), US dollars (`$49.99`), accounting negatives (`($10.00)`), and zero-cent dashes (`49,- CHF`), while quarantining broken rows (`"Contact sales"`) via `on_error="skip"`.

```python
--8<-- "examples/recipes/r06_price_formats.py"
```

```text
--8<-- "examples/recipes/r06_price_formats.out"
```

## 7. Responsive images (`srcset`)

- **Engine:** `auto` (`stream`) | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Parses WHATWG `srcset` candidates, drops invalid descriptors (`0w`) and first-wins width duplicates, selects `"max"` or `min_width`, and resolves URLs against `<base href>`. Reference: [MDN — Responsive images](https://developer.mozilla.org/en-US/docs/Web/HTML/Guides/Responsive_images).

```python
--8<-- "examples/recipes/r07_responsive_srcset.py"
```

```text
--8<-- "examples/recipes/r07_responsive_srcset.out"
```
