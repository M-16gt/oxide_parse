import json
import pathlib

from oxide_parse import T, compile, follow, paginate

DATA = pathlib.Path(__file__).resolve().parent if "__file__" in globals() else pathlib.Path("docs/examples/books_to_scrape")
PAGES = {
    "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html": (DATA / "category_page1.html").read_text(encoding="utf-8"),
    "https://books.toscrape.com/catalogue/category/books/mystery_3/page-2.html": (DATA / "category_page2.html").read_text(encoding="utf-8"),
    "https://books.toscrape.com/catalogue/book_1000.html": (DATA / "book_1000.html").read_text(encoding="utf-8"),
    "https://books.toscrape.com/catalogue/book_999.html": (DATA / "book_999.html").read_text(encoding="utf-8"),
    "https://books.toscrape.com/catalogue/book_998.html": (DATA / "book_998.html").read_text(encoding="utf-8"),
}

detail_schema = {
    "upc": T.kv("UPC").text().strip(),
    "description": T.css("#product_description + p").text().strip(),
    "stock": T.kv("Availability").text().regex(r"(\d+)\s+available", 1).int(),
}

card_schema = {
    "title": T.css("h3 a").attr("title"),
    "price": T.css(".price_color").text().price(),
    "rating": T.css(".star-rating").attr("class").split(" ").at(1),
    "url": T.css("h3 a").attr("href").url(),
    "details": follow(T.css("h3 a").attr("href").url(), detail_schema),
}

schema = {
    "category": T.css(".page-header h1").text().strip(),
    "books": paginate(
        T.css(".product_pod").map(card_schema),
        T.css("li.next a").attr("href").url(),
        max_pages=2,
    ),
}

start_url = "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html"
data = compile(schema, backend="lite").extract(
    PAGES[start_url],
    meta={"base_url": start_url},
    fetch=lambda url, **_: PAGES[url],
)
print(json.dumps(data, indent=2))
