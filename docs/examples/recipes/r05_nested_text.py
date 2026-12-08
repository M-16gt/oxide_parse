import json

from oxide_parse import T, compile

html = """
<h2 class="title">
  ThinkPad X1
  <span class="badge">NEW</span>
  <span class="sr-only">Internal promo</span>
  <small>Gen 12</small>
</h2>
"""

schema = {
    "own_only": T.css("h2.title").own_text(" ", strip=True),
    "full_text": T.css("h2.title").text(" ", strip=True),
    "without_noise": T.css("h2.title").text(" ", strip=True, without=".badge, .sr-only"),
}

print(json.dumps(compile(schema, backend="auto").extract(html), indent=2))
