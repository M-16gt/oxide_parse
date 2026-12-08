# Step 5: Complete Books to Scrape Parser

Download all artifacts into one folder (include the 5 HTML fixtures for `--offline`), or run directly from a repository checkout:
- **Parser script:** [parser.py](../examples/books_to_scrape/parser.py)
- **Exported IR schema:** [schema.json](../examples/books_to_scrape/schema.json)
- **Expected JSON output:** [expected.json](../examples/books_to_scrape/expected.json)
- **Offline HTML fixtures** (place in the same folder as `parser.py` for `--offline`): [category_page1.html](../examples/books_to_scrape/category_page1.html), [category_page2.html](../examples/books_to_scrape/category_page2.html), [book_1000.html](../examples/books_to_scrape/book_1000.html), [book_999.html](../examples/books_to_scrape/book_999.html), [book_998.html](../examples/books_to_scrape/book_998.html)

## Run Modes

Run offline against the bundled HTML snapshots (`category_page1.html`, `category_page2.html`, `book_*.html`), or fetch live pages over HTTP via `guard_fetch`:

```bash
# Offline run from the standalone downloaded folder
python parser.py --offline

# Offline run from a repository checkout
python docs/examples/books_to_scrape/parser.py --offline

# Live run over HTTP (timeouts and SSRF guard active)
python parser.py --url https://books.toscrape.com/catalogue/category/books/mystery_3/index.html
```

## Complete Script

```python
--8<-- "examples/books_to_scrape/parser.py"
```

## Exported IR Schema (`schema.json`)

```json
--8<-- "examples/books_to_scrape/schema.json"
```

## Expected Output (`expected.json`)

```json
--8<-- "examples/books_to_scrape/expected.json"
```

Also verify the schema structure at any time with `oxide-parse validate docs/examples/books_to_scrape/schema.json --backend lite`.
