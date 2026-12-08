import json

from oxide_parse import T, compile

html = """
<div class="row"><i>Item A</i><b>1 299,50 €</b></div>
<div class="row"><i>Item B</i><b>$49.99</b></div>
<div class="row"><i>Credit</i><b>($10.00)</b></div>
<div class="row"><i>ZeroCents</i><b>49,- CHF</b></div>
<div class="row"><i>Broken</i><b>Contact sales</b></div>
"""

schema = {
    "items": T.css(".row").map(
        {
            "name": T.css("i").text(),
            "price": T.css("b").text().price().required(),
        },
        on_error="skip",
    )
}

det = compile(schema, backend="auto").extract_detailed(html)
print(json.dumps({"data": det.data, "errors": det.errors}, indent=2))
