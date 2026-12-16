# Practical Recipes Catalog

Search by symptom or extraction task. Every recipe states its **Engine**, **Minimum version** (`0.9.1.9`), **External dependencies**, and **Transport**, and runs offline in CI against saved snapshots.

## Find by Task

| Need / Symptom | Jump to Recipe | Engine | Transport |
|---|---|---|---|
| **Missing price / partial failure** (`on_error="skip"`) | [6. Prices in mixed formats](01_cards_tables_and_prices.md#6-price-in-multiple-formats) | `auto` (`stream`) | Offline / HTTP |
| **Broken table** (`rowspan`, nested tables) | [4. Broken HTML tables](01_cards_tables_and_prices.md#4-broken-tables-and-spans) | `lite` / `scraper` | Offline / HTTP |
| **JSON inside HTML** (`__NEXT_DATA__`, Flight) | [9. App state inside HTML](02_json_apis_and_xml.md#9-app-state-inside-html) | `lite` | Offline / HTTP |
| **Data after click / infinite scroll** | [15. Show More & infinite scroll](03_javascript_and_browser.md#15-show-more-and-infinite-scroll) | `lite` | Browser (`playwright` / `crawlee`) |
| **Site redesigned markup** | [18. Adaptive selector survival](04_rag_adaptive_pdf_and_resilience.md#18-site-changed-layout-adaptive) | `lite` | Offline / HTTP |
| **PDF text & scanned OCR** | [19. Text PDF & scanned OCR](04_rag_adaptive_pdf_and_resilience.md#19-text-pdf-and-scanned-pdf-ocr) | Python helper | Local / OCR callback |

## All 20 Recipes

### Cards, Tables & Prices ([01_cards_tables_and_prices.md](01_cards_tables_and_prices.md))

| # | Recipe | Engine | Min Version | External Deps |
|---|---|---|---|---|
| 1 | [Quotes, authors & tags](01_cards_tables_and_prices.md#1-quotes-authors-and-tags) | `lite` | `0.9.1.9` | None (HTTP client optional) |
| 2 | [Product variants & Crawl4AI migration](01_cards_tables_and_prices.md#2-catalog-variants-and-crawl4ai-migration) | `lite` | `0.9.1.9` | None |
| 3 | [Specs without classes (`kv`, `group_by`)](01_cards_tables_and_prices.md#3-specs-without-stable-classes) | `lite` | `0.9.1.9` | None |
| 4 | [Broken HTML tables](01_cards_tables_and_prices.md#4-broken-tables-and-spans) | `lite` / `scraper` | `0.9.1.9` | None |
| 5 | [Text with nested tags](01_cards_tables_and_prices.md#5-text-with-nested-tags) | `auto` (`stream`) | `0.9.1.9` | None |
| 6 | [Price in multiple formats](01_cards_tables_and_prices.md#6-price-in-multiple-formats) | `auto` (`stream`) | `0.9.1.9` | None |
| 7 | [Responsive images (`srcset` + `<base>`)](01_cards_tables_and_prices.md#7-responsive-images-srcset) | `auto` (`stream`) | `0.9.1.9` | None |

### Structured Data, JSON APIs & XML ([02_json_apis_and_xml.md](02_json_apis_and_xml.md))

| # | Recipe | Engine | Min Version | External Deps |
|---|---|---|---|---|
| 8 | [Product JSON-LD & priority fallback](02_json_apis_and_xml.md#8-product-json-ld-and-fallback) | `lite` | `0.9.1.9` | None |
| 9 | [App state inside HTML](02_json_apis_and_xml.md#9-app-state-inside-html) | `lite` | `0.9.1.9` | None |
| 10 | [Open Library JSON API search](02_json_apis_and_xml.md#10-json-api-book-search) | `json` | `0.9.1.9` | None (HTTP client optional) |
| 11 | [REST `Link` & GraphQL `endCursor`](02_json_apis_and_xml.md#11-rest-and-graphql-api-pagination) | `json` | `0.9.1.9` | None (HTTP client optional) |
| 12 | [HTML `<td>` fragment inside JSON](02_json_apis_and_xml.md#12-html-fragment-inside-json) | `json` | `0.9.1.9` | None |
| 13 | [XML Sitemap index & RSS/Atom](02_json_apis_and_xml.md#13-xml-sitemaps-and-rss-feeds) | `xml` | `0.9.1.9` | None |

### JavaScript & Browser Capture ([03_javascript_and_browser.md](03_javascript_and_browser.md))

| # | Recipe | Engine | Min Version | External Deps |
|---|---|---|---|---|
| 14 | [Data rendered after JavaScript](03_javascript_and_browser.md#14-data-appearing-after-javascript) | `json` / `auto` | `0.9.1.9` | API (None) / Browser (`playwright`) |
| 15 | [Show More & infinite scroll](03_javascript_and_browser.md#15-show-more-and-infinite-scroll) | `lite` | `0.9.1.9` | `playwright` / `crawlee` |
| 16 | [`iframe` & open Shadow DOM](03_javascript_and_browser.md#16-iframe-and-open-shadow-dom) | `lite` | `0.9.1.9` | `playwright` for frames / shadow roots |

### RAG, Adaptive, PDF & Fault-Tolerant Crawls ([04_rag_adaptive_pdf_and_resilience.md](04_rag_adaptive_pdf_and_resilience.md))

| # | Recipe | Engine | Min Version | External Deps |
|---|---|---|---|---|
| 17 | [Clean article Markdown for RAG](04_rag_adaptive_pdf_and_resilience.md#17-clean-article-markdown-for-rag) | `lite` | `0.9.1.9` | None |
| 18 | [Site changed layout (`adaptive`)](04_rag_adaptive_pdf_and_resilience.md#18-site-changed-layout-adaptive) | `lite` | `0.9.1.9` | None (LLM optional via `repair`) |
| 19 | [Text PDF & scanned PDF OCR](04_rag_adaptive_pdf_and_resilience.md#19-text-pdf-and-scanned-pdf-ocr) | Python helper | `0.9.1.9` | None (OCR engine optional) |
| 20 | [Crawl with partial failures](04_rag_adaptive_pdf_and_resilience.md#20-crawl-with-partial-failures) | `lite` | `0.9.1.9` | None (HTTP client optional) |
