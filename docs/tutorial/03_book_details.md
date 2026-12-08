# Step 3: Book Detail Page and Specifications

Each [book page](https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html) holds fields not visible in the category grid: the `UPC`, full product description, and numeric inventory stock count.

Instead of brittle row indices like `tr:nth-child(4)`, select specification table values by their label with `T.kv("UPC")` and `T.kv("Availability")`. Under the hood, `T.kv()` compiles to a scoped XPath (`th`/`dt`/`td` label -> `following-sibling::*[1]`), remaining stable even if rows reorder.

Chain `follow(T.css("h3 a").attr("href").url(), detail_schema)` directly inside `card_schema` so `oxide_parse` drives all page requests through your `fetch` callback.

## Schema & Output (`backend="lite"`)

```python
--8<-- "examples/books_to_scrape/step3_details.py"
```

```text
--8<-- "examples/books_to_scrape/step3_details.out"
```

**Next:** [Step 4 — Errors in Real Data](04_real_world_errors.md).
