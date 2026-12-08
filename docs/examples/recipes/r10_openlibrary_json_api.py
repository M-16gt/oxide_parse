import json

from oxide_parse import T, compile, paginate

API_PAGES = {
    "https://openlibrary.org/search.json?q=python&page=1": json.dumps(
        {
            "numFound": 2,
            "next_url": "https://openlibrary.org/search.json?q=python&page=2",
            "docs": [
                {
                    "title": "Fluent Python",
                    "author_name": ["Luciano Ramalho"],
                    "editions": {"docs": [{"isbn": ["9781492056355"]}]},
                }
            ],
        }
    ),
    "https://openlibrary.org/search.json?q=python&page=2": json.dumps(
        {
            "numFound": 2,
            "next_url": None,
            "docs": [{"title": "Effective Python", "author_name": ["Brett Slatkin"]}],
        }
    ),
}

doc_schema = {
    "title": T["title"],
    "author": T["author_name"][0],
    "isbn": T["editions"]["docs"][0]["isbn"][0].default("unknown"),
}

schema = paginate(
    T["docs"].map(doc_schema),
    T["next_url"],
    max_pages=2,
)

start = "https://openlibrary.org/search.json?q=python&page=1"
data = compile(schema, backend="json").extract(
    API_PAGES[start],
    meta={"base_url": start},
    fetch=lambda url, **_: API_PAGES[url],
)
print(json.dumps(data, indent=2))
