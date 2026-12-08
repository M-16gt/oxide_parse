"""Complete Books to Scrape parser using oxide_parse.

Usage:
    python docs/examples/books_to_scrape/parser.py --offline
    python docs/examples/books_to_scrape/parser.py --url https://books.toscrape.com/catalogue/category/books/mystery_3/index.html
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.request

from oxide_parse import T, compile, follow, guard_fetch, paginate

DATA = (
    pathlib.Path(__file__).resolve().parent
    if "__file__" in globals()
    else pathlib.Path("docs/examples/books_to_scrape")
)

DETAIL_SCHEMA = {
    "upc": T.kv("UPC").text().strip(),
    "description": T.css("#product_description + p").text().strip(),
    "stock": T.kv("Availability").text().regex(r"(\d+)\s+available", 1).int(),
}

CARD_SCHEMA = {
    "title": T.css("h3 a").attr("title"),
    "price": T.css(".price_color").text().price().required(),
    "in_stock": T.css(".instock").text().strip().contains("In stock"),
    "rating": T.css(".star-rating").attr("class").split(" ").at(1),
    "url": T.css("h3 a").attr("href").url(),
    "details": follow(T.css("h3 a").attr("href").url(), DETAIL_SCHEMA, on_error="null"),
}

SCHEMA = {
    "category": T.css(".page-header h1").text().strip(),
    "books": paginate(
        T.css(".product_pod").map(CARD_SCHEMA, on_error="skip"),
        T.css("li.next a").attr("href").url(),
        max_pages=2,
        on_error="stop",
    ),
}

START_URL = "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html"


def _offline_fetch(url: str, **_) -> str:
    fixtures = {
        "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html": "category_page1.html",
        "https://books.toscrape.com/catalogue/category/books/mystery_3/page-2.html": "category_page2.html",
        "https://books.toscrape.com/catalogue/book_1000.html": "book_1000.html",
        "https://books.toscrape.com/catalogue/book_999.html": "book_999.html",
        "https://books.toscrape.com/catalogue/book_998.html": "book_998.html",
    }
    name = fixtures.get(url)
    if name is None:
        raise FileNotFoundError(f"Offline fixture not found for {url}")
    return (DATA / name).read_text(encoding="utf-8")


def _http_fetch(url: str, **_) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "oxide-parse-tutorial/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read()


def run(url: str, *, offline: bool) -> dict:
    plan = compile(SCHEMA, backend="lite")
    if offline:
        html = _offline_fetch(url)
        fetch_fn = _offline_fetch
    else:
        fetch_fn = guard_fetch(_http_fetch)
        html = fetch_fn(url)
    det = plan.extract_detailed(html, meta={"base_url": url}, fetch=fetch_fn)
    return {"data": det.data, "errors": det.errors}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Books to Scrape extractor")
    ap.add_argument("--offline", action="store_true", help="Run against saved HTML fixtures")
    ap.add_argument("--url", default=START_URL, help="Starting category URL")
    args = ap.parse_args(argv)
    out = run(args.url, offline=args.offline)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
