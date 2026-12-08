import json

from oxide_parse import T, compile, follow

pages = {
    "https://quotes.toscrape.com/": """
    <div class="quote">
      <span class="text">The world as we have created it is a process of our thinking.</span>
      <small class="author">Albert Einstein</small><a href="/author/Albert-Einstein">(about)</a>
      <div class="tags"><a class="tag">change</a><a class="tag">thinking</a></div>
    </div>
    <div class="quote">
      <span class="text">A day without sunshine is like, you know, night.</span>
      <small class="author">Steve Martin</small><a href="/author/Steve-Martin">(about)</a>
      <div class="tags"><a class="tag">humor</a><a class="tag">obvious</a></div>
    </div>
    """,
    "https://quotes.toscrape.com/author/Steve-Martin": "<span class='author-born-date'>August 14, 1945</span>",
}

schema = (
    T.css(".quote")
    .map(
        {
            "text": T.css(".text").text().strip(),
            "author": T.css(".author").text().strip(),
            "tags": T.css(".tag").map(T.text()),
            "bio_url": T.css("a[href*='/author/']").attr("href").url(),
        }
    )
    .filter(T["tags"].contains("humor"))
    .map(
        {
            "text": T["text"],
            "author": T["author"],
            "tags": T["tags"],
            "born": follow(T["bio_url"], T.css(".author-born-date").text()),
        }
    )
)

data = compile(schema, backend="lite").extract(
    pages["https://quotes.toscrape.com/"],
    meta={"base_url": "https://quotes.toscrape.com/"},
    fetch=lambda url, **_: pages[url],
)
print(json.dumps(data, indent=2))
