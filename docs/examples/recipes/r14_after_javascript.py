import json

from oxide_parse import T, compile

# Path A: site fetches JSON from its API endpoint -> parse JSON directly without a browser.
api_json = '{"quotes": [{"text": "Code is humor.", "author": {"name": "Dev"}}]}'
from_api = compile(T["quotes"].map({"text": T["text"], "author": T["author"]["name"]}), backend="json").extract(api_json)

# Path B: when no API is convenient, capture the JS-rendered DOM HTML from a browser and extract.
rendered_html = '<div class="quote"><span class="text">Code is humor.</span><small class="author">Dev</small></div>'
from_dom = compile(
    T.css(".quote").map({"text": T.css(".text").text(), "author": T.css(".author").text()}),
    backend="auto",
).extract(rendered_html)

print(json.dumps({"from_api": from_api, "from_browser_dom": from_dom}, indent=2))
