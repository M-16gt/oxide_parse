import json
import pathlib

from oxide_parse import T, compile

DATA = pathlib.Path(__file__).resolve().parent if "__file__" in globals() else pathlib.Path("docs/examples/books_to_scrape")
html = (DATA / "category_page1.html").read_text(encoding="utf-8")

# Visible link text is truncated ("A Light in the ..."); the full title lives in the `title` attribute.
schema = {
    "category": T.css(".page-header h1").text().strip(),
    "books": T.css(".product_pod").map(
        {
            "visible_text": T.css("h3 a").text().strip(),
            "title": T.css("h3 a").attr("title"),
            "price": T.css(".price_color").text().price(),
            "in_stock": T.css(".instock").text().strip().contains("In stock"),
            "rating": T.css(".star-rating").attr("class").split(" ").at(1),
            "url": T.css("h3 a").attr("href").url(),
        }
    ),
}

plan = compile(schema, backend="auto")
data = plan.extract(html, meta={"base_url": "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html"})
print(json.dumps(data, indent=2))
