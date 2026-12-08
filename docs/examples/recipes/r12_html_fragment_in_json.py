import json

from oxide_parse import T, compile

api_response = {
    "rows": [
        {"id": 101, "cells_html": "<td class='sku'>BK-1</td><td class='qty'>14</td>"},
        {"id": 102, "cells_html": "<td class='sku'>BK-2</td><td class='qty'>3</td>"},
    ]
}

schema = T["rows"].map(
    {
        "id": T["id"],
        "cells": T["cells_html"].parse_html(
            {"sku": T.css(".sku").text(), "qty": T.css(".qty").text().int()},
            fragment="tr",
        ),
    }
)

print(json.dumps(compile(schema, backend="json").extract(json.dumps(api_response)), indent=2))
