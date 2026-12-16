# Recipes 17–20: RAG Markdown, Adaptive, PDF & Resilience

## 17. Clean article Markdown for RAG

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Selects `<article>`, excludes ads/menus (`without=".ad"`), and converts headings, links, lists, and tables to [CommonMark](https://spec.commonmark.org/0.31.2/)-compliant Markdown. Reference: [Crawl4AI Markdown generation](https://docs.crawl4ai.com/core/markdown-generation/).

```python
--8<-- "examples/recipes/r17_rag_markdown.py"
```

```text
--8<-- "examples/recipes/r17_rag_markdown.out"
```

## 18. Site changed layout (`adaptive`)

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None (LLM optional via `repair`) | **Transport:** Offline / HTTP client

Learns structural and sample-value fingerprints from layout v1, automatically relocates renamed tags/classes on v2 (`threshold=0.35`), and surfaces a structured repair miss when strict confidence rejects low-similarity matches.

```python
--8<-- "examples/recipes/r18_adaptive_redesign.py"
```

```text
--8<-- "examples/recipes/r18_adaptive_redesign.out"
```

## 19. Text PDF and scanned PDF OCR

- **Engine:** Python helper | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None (OCR library optional in callback) | **Transport:** Local / OCR callback

Extracts embedded text directly from uncompressed or `FlateDecode` PDF content streams (`ToUnicode` CMap supported), and delegates image-only scanned PDFs to your `ocr=` callback automatically.

```python
--8<-- "examples/recipes/r19_pdf_text_and_ocr.py"
```

```text
--8<-- "examples/recipes/r19_pdf_text_and_ocr.out"
```

## 20. Crawl with partial failures

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None (HTTP client optional) | **Transport:** Offline / HTTP client

Combines `crawl(..., on_error="collect")` (deduplicating back-links and collecting failed URL errors without halting the frontier) and `follow(..., on_error="null")` so partial extraction data survives. Request timeouts and retry backoff are handled in your HTTP callback (see [Follow & Crawling Guide](../guide/06_follow_and_crawling.md)).

```python
--8<-- "examples/recipes/r20_partial_failure_crawl.py"
```

```text
--8<-- "examples/recipes/r20_partial_failure_crawl.out"
```
