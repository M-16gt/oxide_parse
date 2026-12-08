import json

from oxide_parse import T, compile

# HTML captured from a browser after clicking "Show more" / scrolling down.
# Overlapping cards can appear twice between pagination batches.
feed_html = """
<div class="post" data-id="p1"><h4>First Post</h4></div>
<div class="post" data-id="p2"><h4>Second Post</h4></div>
<div class="post" data-id="p2"><h4>Second Post</h4></div>
<div class="post" data-id="p3"><h4>Third Post</h4></div>
"""

schema = (
    T.css(".post")
    .map({"id": T.attr("data-id"), "title": T.css("h4").text()})
    .unique(by=T["id"], keep="first")
)

print(json.dumps(compile(schema, backend="lite").extract(feed_html), indent=2))
