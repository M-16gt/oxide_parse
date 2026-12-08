import json
import pathlib

from oxide_parse import T, compile, follow

DATA = pathlib.Path(__file__).resolve().parent if "__file__" in globals() else pathlib.Path("docs/examples/books_to_scrape")
PAGES = {
    "https://books.toscrape.com/catalogue/book_1000.html": (DATA / "book_1000.html").read_text(encoding="utf-8"),
    # book_missing.html is intentionally absent to simulate HTTP 503 on a book detail page.
}


def fetch_book(url: str, **_) -> str:
    if url not in PAGES:
        raise RuntimeError(f"HTTP 503 for {url}")
    return PAGES[url]


detail_schema = {
    "upc": T.kv("UPC").text().strip(),
    "stock": T.kv("Availability").text().regex(r"(\d+)\s+available", 1).int(),
}

schema = T.css(".product_pod").map(
    {
        "title": T.css("h3 a").attr("title"),
        # `.required()` quarantines cards whose price could not be parsed instead of dropping the whole page.
        "price": T.css(".price_color").text().price().required(),
        "details": follow(T.css("h3 a").attr("href").url(), detail_schema, on_error="null"),
    },
    on_error="skip",
)

corrupted_html = (DATA / "category_corrupted.html").read_text(encoding="utf-8")
det = compile(schema, backend="lite").extract_detailed(
    corrupted_html,
    meta={"base_url": "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html"},
    fetch=fetch_book,
)
print(json.dumps({"data": det.data, "errors": det.errors}, indent=2))
