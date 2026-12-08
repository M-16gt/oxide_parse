# Step 1: First Catalog Page Cards

On [Books to Scrape](https://books.toscrape.com/), each catalog card is wrapped in `<article class="product_pod">`.

## Where to Inspect the Source HTML

Open browser DevTools (`Inspect`) on a book card:
- The visible link text inside `<h3><a>` is truncated when titles are long (`"A Light in the ..."`).
- The full untruncated title sits on the **`title` attribute** (`title="A Light in the Attic"`).
- The price sits inside `<p class="price_color">£51.77</p>`, and stock availability in `<p class="instock availability">In stock</p>`.
- The star rating (`One` .. `Five`) is the second CSS class on `<p class="star-rating Three">`.

Using `.attr("title")` instead of `.text()` ensures full titles are never truncated. Passing `meta={"base_url": ...}` lets `.url()` resolve card links into absolute URLs automatically.

## Schema & Output (`backend="auto"` -> `stream`)

```python
--8<-- "examples/books_to_scrape/step1_cards.py"
```

```text
--8<-- "examples/books_to_scrape/step1_cards.out"
```

**Next:** [Step 2 — Category and Pagination](02_category_pagination.md).
