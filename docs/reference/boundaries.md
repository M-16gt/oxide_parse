# Architectural Boundaries: Extraction, HTTP, Browser

`oxide_parse` separates pure CPU extraction from network I/O and JavaScript runtime automation. Keeping these layers distinct preserves deterministic parsing, GIL-free Rust speed, and zero-IO testability.

## Responsibility Matrix

| Responsibility | Owner | Notes |
|---|---|---|
| HTML/XML/JSON parsing, CSS & XPath | `oxide_parse` | Native Rust (`stream`, `lite`, `scraper`, `xml`, `json`) |
| Schema IR, validation & code generation | `oxide_parse` | `to_ir`, `validate_ir`, `decompile`, `ir.schema.json` |
| State machine (`follow`, `paginate`, `repair`) | `oxide_parse` | Zero-IO `Session` yields URLs/repairs to driver |
| URL canonicalization & SSRF guard | `oxide_parse` | `canonicalize_url`, `validate_fetch_url`, `guard_fetch` |
| HTTP requests, cookies, TLS, timeouts, retries | Your HTTP client (`urllib`, `httpx`, `aiohttp`) | Passed into `extract(..., fetch=...)` or `crawl(..., fetch=...)` |
| JS execution, clicks, scrolling, `:hover`/`:focus`, Shadow DOM / `iframe` capture | Browser tool (`playwright`, `crawlee`, CDP) | Captures rendered HTML or fragments and feeds them into `oxide_parse` |

## Minimal Setup Example

Your HTTP function owns headers, timeouts, and retry backoff, while `oxide_parse` handles relative URL resolution, schema execution, and table label lookups:

```python
--8<-- "examples/home/boundaries_demo.py"
```

```text
--8<-- "examples/home/boundaries_demo.out"
```

## When You Do Not Need a Browser

- Static catalog cards, tables, JSON-LD, Microdata, OpenGraph, `__NEXT_DATA__`, Next.js Flight (`self.__next_f`).
- Paginated HTML catalogs, XML Sitemaps, RSS/Atom feeds, and JSON/REST/GraphQL APIs.
- Hybrid API/SPA sites where the browser makes a visible XHR/fetch call returning JSON or HTML fragments (`parse_html`).

## When a Browser Is Required

- Sites behind JS-only anti-bot challenges or requiring rendered UI state (`:hover`, `:focus`, computed visibility).
- Infinite feeds and buttons (`Load more`) that expose no replayable cursor/offset API.
- Embedded open Shadow DOM components (`element.shadowRoot.innerHTML`) or third-party `<iframe>` documents (`closed` shadow roots cannot be read via standard DOM scripting).
