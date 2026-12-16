# Recipes 8–13: Structured Data, JSON APIs & XML

## 8. Product JSON-LD and fallback

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Unfolds JSON-LD `@graph`, resolves `@id` references (`resolve_refs=True`), and merges JSON-LD -> Microdata -> visible HTML prices with `coalesce()`. Reference: [Google — Product structured data](https://developers.google.com/search/docs/appearance/structured-data/product-snippet).

```python
--8<-- "examples/recipes/r08_json_ld_priority.py"
```

```text
--8<-- "examples/recipes/r08_json_ld_priority.out"
```

## 9. App state inside HTML

- **Engine:** `lite` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Demonstrates all three embedded state patterns in one document: `__NEXT_DATA__` via `parse_json()`, global JS assignment via `js_json()`, and Next.js App Router Flight chunks via `next_flight()`. Reference: [Next.js — getServerSideProps](https://nextjs.org/docs/pages/building-your-application/data-fetching/get-server-side-props).

```python
--8<-- "examples/recipes/r09_app_state_html.py"
```

```text
--8<-- "examples/recipes/r09_app_state_html.out"
```

## 10. JSON API book search

- **Engine:** `json` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Reads Open Library search responses (`docs`, `author_name`, nested `editions.docs`), defaults missing editions cleanly, and paginates with `max_pages=2`. Reference: [Open Library Search API](https://openlibrary.org/dev/docs/api/search).

```python
--8<-- "examples/recipes/r10_openlibrary_json_api.py"
```

```text
--8<-- "examples/recipes/r10_openlibrary_json_api.out"
```

## 11. REST and GraphQL API pagination

- **Engine:** `json` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Covers REST `Link: <...>; rel="next"` headers (`T.meta("headers")["link"].link_header("next")`) and GraphQL cursor pagination returning request dicts with `endCursor`. References: [GitHub REST pagination](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api) · [GraphQL Pagination](https://graphql.org/learn/pagination/).

```python
--8<-- "examples/recipes/r11_api_pagination_rest_graphql.py"
```

```text
--8<-- "examples/recipes/r11_api_pagination_rest_graphql.out"
```

## 12. HTML fragment inside JSON

- **Engine:** `json` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

When an API embeds `<td>...</td>` table cells as a JSON string, pass `fragment="tr"` to `parse_html()` so HTML5 table-row parsing preserves the cells instead of dropping them.

```python
--8<-- "examples/recipes/r12_html_fragment_in_json.py"
```

```text
--8<-- "examples/recipes/r12_html_fragment_in_json.out"
```

## 13. XML sitemaps and RSS feeds

- **Engine:** `xml` | **Min version:** `oxide-parse >= 0.9.1.9` | **External deps:** None | **Transport:** Offline / HTTP client

Walks a sitemap index -> `<urlset>` via `follow(..., format="xml")` and reads namespaced RSS `content:encoded` CDATA HTML payloads. Reference: [Sitemap Protocol](https://sitemaps.org/protocol.html).

```python
--8<-- "examples/recipes/r13_xml_sitemap_rss.py"
```

```text
--8<-- "examples/recipes/r13_xml_sitemap_rss.out"
```
