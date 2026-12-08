import json

from oxide_parse import T, compile

html = """
<head><base href="https://cdn.example/shop/"></head>
<body>
  <img id="hero" srcset="img/hero-400.jpg 400w, img/hero-800.jpg 800w, img/bad.jpg 0w, img/dup.jpg 400w">
</body>
"""

schema = {
    "largest": T.css("#hero").attr("srcset").parse_srcset("max")["url"].url(),
    "at_least_350": T.css("#hero").attr("srcset").parse_srcset(min_width=350)["url"].url(),
    "valid_candidates": T.css("#hero").attr("srcset").parse_srcset().map(T["url"].url()),
}

print(json.dumps(compile(schema, backend="auto").extract(html), indent=2))
