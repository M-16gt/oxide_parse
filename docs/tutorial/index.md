# Main Tutorial: Books to Scrape

One continuous project from the first HTML book card to a downloadable production catalog extractor, inspired by [Books to Scrape](https://books.toscrape.com/) and the progression of the [Scrapy Tutorial](https://docs.scrapy.org/en/latest/intro/tutorial.html).

- **Minimum version:** `oxide-parse >= 9.1.5` (Steps 1–3 run on `>= 9.1.4`; Steps 4–5 use `on_error` in `follow`/`paginate` added in `9.1.5`)
- **External dependencies:** None (standard library `urllib` for optional HTTP mode)
- **Engines used:** `stream` (`backend="auto"`) in Step 1, `lite` (`backend="lite"`) in Steps 2–5

## Lesson Roadmap

| Step | Topic | Key Primitives | Page |
|---|---|---|---|
| 1 | First catalog page cards | `T.css`, `attr("title")`, `price()`, `url()` | [01_catalog_cards.md](01_catalog_cards.md) |
| 2 | Category pagination to JSON | `paginate(..., max_pages=2)` | [02_category_pagination.md](02_category_pagination.md) |
| 3 | Book detail page specifications | `follow()`, `T.kv()`, adjacent CSS `+` | [03_book_details.md](03_book_details.md) |
| 4 | Handling corrupted real-world data | `map(..., on_error="skip")`, `follow(..., on_error="null")` | [04_real_world_errors.md](04_real_world_errors.md) |
| 5 | Complete downloadable parser | Standalone script, JSON IR, offline & HTTP CLI | [05_complete_parser.md](05_complete_parser.md) |

All examples execute offline against saved HTML snapshots in this repository so builds remain fast and deterministic regardless of external network availability.
