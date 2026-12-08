import json

from oxide_parse import T, compile, crawl, follow

PAGES = {
    "https://site.test/": "<p>Home</p><a href='/ok'>ok</a><a href='/broken'>bad</a>",
    "https://site.test/ok": "<p>OK page</p><a href='/'>back-to-home-cycle</a>",
}


# Retries and HTTP timeouts live inside your fetch callback.
def fetch_site(url: str, **_) -> str:
    if url not in PAGES:
        raise RuntimeError(f"HTTP 500 for {url}")
    return PAGES[url]


crawled = crawl("https://site.test/", T.css("p").text(), fetch=fetch_site, max_depth=1, on_error="collect")
crawl_summary = [{"url": p.url, "data": p.data, "error": p.error} for p in crawled]

follow_det = compile(T.css("a").map({"link": T.attr("href"), "body": follow(T.attr("href").url(), T.css("p").text(), on_error="null")}), backend="lite").extract_detailed(
    PAGES["https://site.test/"],
    meta={"base_url": "https://site.test/"},
    fetch=fetch_site,
)

print(json.dumps({"crawl": crawl_summary, "follow_data": follow_det.data, "follow_errors": follow_det.errors}, indent=2))
