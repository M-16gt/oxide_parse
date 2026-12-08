import json

from oxide_parse import T, compile

html = """
<table id="outer">
  <thead><tr><th>Item</th><th>Plan</th><th>Note</th></tr></thead>
  <tr><td rowspan="2">Core</td><td>Pro</td><td>Main</td></tr>
  <tr><td colspan="2"><table><tr><td>NestedOnly</td></tr></table>Nested caption</td></tr>
</table>
"""

schema = {
    "grid": T.css("#outer").table(mode="grid"),
    "records": T.css("#outer").table(mode="records"),
}

lite_out = compile(schema, backend="lite").extract(html)
scraper_out = compile(schema, backend="scraper").extract(html)
assert lite_out == scraper_out
print(json.dumps(lite_out, indent=2))
