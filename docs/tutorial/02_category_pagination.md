# Step 2: Category and Pagination

Catalog category pages link to subsequent pages via `<li class="next"><a href="page-2.html">next</a></li>`.

Wrap `T.css(".product_pod").map(card_schema)` inside `paginate(..., T.css("li.next a").attr("href").url(), max_pages=2)`. Setting `max_pages=2` bounds the crawl to two category pages and prevents unbounded loops during development.

## Schema & Output (`backend="lite"`)

```python
--8<-- "examples/books_to_scrape/step2_pagination.py"
```

```text
--8<-- "examples/books_to_scrape/step2_pagination.out"
```

**Next:** [Step 3 — Book Detail Page](03_book_details.md).
