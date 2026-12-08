import json

from oxide_parse import T, compile, follow, guard_fetch

pages = {
    "https://books.toscrape.com/catalogue/a-light_1000/index.html": (
        "<table class='table'><tr><th>UPC</th><td>a897fe39b1053632</td></tr></table>"
    )
}


# 1. HTTP layer owns timeouts, retries, headers, and status codes; guard_fetch blocks SSRF targets.
def http_get(url: str) -> str:
    for attempt in range(2):
        if url in pages:
            return pages[url]
        if attempt == 1:
            raise RuntimeError(f"HTTP 404: {url}")
    raise RuntimeError("unreachable")


guarded_fetch = guard_fetch(http_get)

# 2. Extraction layer owns parsing, DOM navigation, follow() state machine, and normalization.
schema = {
    "title": T.css("h3 a").attr("title"),
    "upc": follow(T.css("h3 a").attr("href").url(), T.kv("UPC").text()),
}

index_html = '<h3><a href="catalogue/a-light_1000/index.html" title="A Light in the Attic">...</a></h3>'
result = compile(schema).extract(
    index_html,
    meta={"base_url": "https://books.toscrape.com/"},
    fetch=guarded_fetch,
)
print(json.dumps(result, indent=2))
