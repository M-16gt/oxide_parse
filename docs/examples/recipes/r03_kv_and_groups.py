import json

from oxide_parse import T, compile

html = """
<table class="specs">
  <tr><th>Weight</th><td>210 g</td></tr>
  <tr><th>Interface</th><td>USB-C</td></tr>
</table>
<div class="catalog">
  <h3>Electronics</h3><p>Router</p><p>Switch</p>
  <h3>Cables</h3><p>Cat6A 2m</p>
</div>
"""

schema = {
    "weight": T.kv("Weight").text(),
    "interface": T.kv("Interface").text(),
    "groups": T.css(".catalog").group_by("h3").map(
        {
            "category": T.first().text(),
            "items": T.rest().map(T.text()),
        }
    ),
}

print(json.dumps(compile(schema, backend="lite").extract(html), indent=2))
