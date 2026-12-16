# Recipes 14–16: JavaScript & Browser Automation

These scenarios either intercept the backend JSON API directly or pair `oxide_parse` with a headless browser (`playwright` or `crawlee`). See [Boundaries: Extraction, HTTP, Browser](../reference/boundaries.md).

## 14. Data appearing after JavaScript

- **Engine:** `json` (Path A) / `auto` (Path B) | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** API path: None · Browser path: `playwright` | **Transport:** HTTP or Browser

Check Network DevTools first: sites like [Quotes to Scrape JS](https://quotes.toscrape.com/js/) often embed data or call an API endpoint directly, avoiding browser overhead ([Scrapy — dynamic content](https://docs.scrapy.org/en/latest/topics/dynamic-content.html)). If rendering is unavoidable, capture `page.content()` in Playwright and extract with `oxide_parse`:

```python
# skip-doctest: browser driver snippet (requires `pip install playwright`)
from playwright.sync_api import sync_playwright
from oxide_parse import T, compile

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page()
    page.goto("https://quotes.toscrape.com/js/", wait_until="networkidle")
    rendered_html = page.content()
    browser.close()
```

Offline extraction comparison (API JSON vs browser-rendered DOM):

```python
--8<-- "examples/recipes/r14_after_javascript.py"
```

```text
--8<-- "examples/recipes/r14_after_javascript.out"
```

## 15. Show More and infinite scroll

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** `playwright` or `crawlee` | **Transport:** Browser required

Use Playwright or [Crawlee Python](https://crawlee.dev/python/docs/quick-start) / [Crawl4AI page interaction](https://docs.crawl4ai.com/core/page-interaction/) to click `"Show more"` or scroll down in [ToScrape Sandbox](https://sites.toscrape.com/), then pass the captured DOM to `oxide_parse` and deduplicate repeated cards via `.unique(by=T["id"])`:

```python
# skip-doctest: browser click/scroll snippet
for _ in range(3):
    page.get_by_role("button", name="Show more").click()
    page.wait_for_load_state("networkidle")
feed_html = page.locator("#feed").inner_html()
```

Offline extraction and deduplication:

```python
--8<-- "examples/recipes/r15_load_more_infinite_scroll.py"
```

```text
--8<-- "examples/recipes/r15_load_more_infinite_scroll.out"
```

## 16. iframe and open Shadow DOM

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** `playwright` for live frames/shadow roots | **Transport:** Browser required for external `<iframe>` & shadow roots (`srcdoc` works offline)

Browser DOM serialization exposes open shadow roots (`el.shadowRoot.innerHTML`) and same-origin `<iframe>` documents (`contentDocument`); note that `closed` shadow roots cannot be inspected via standard JS without dedicated DevTools/CDP protocol hooks. Inline `<iframe srcdoc="...">` snippets parse directly offline via `.parse_html()`. References: [Playwright locators (Shadow DOM)](https://playwright.dev/docs/locators#locate-in-shadow-dom) · [Playwright frames](https://playwright.dev/docs/frames).

```python
--8<-- "examples/recipes/r16_iframe_and_shadow_dom.py"
```

```text
--8<-- "examples/recipes/r16_iframe_and_shadow_dom.out"
```
