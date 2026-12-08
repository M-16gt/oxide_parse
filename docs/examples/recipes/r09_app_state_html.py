import json

from oxide_parse import T, compile

html = """
<html><head>
  <script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"slug":"x1-carbon"}}}</script>
  <script id="boot">window.__INITIAL_STATE__ = {"currency": "EUR", "vatIncluded": true};</script>
  <script>(self.__next_f=self.__next_f||[]).push([1,"7:[\\"$\\",\\"span\\",null,{\\"updated\\":\\"$D2026-10-01T12:00:00Z\\"}]\\n"])</script>
</head><body></body></html>
"""

schema = {
    "next_pages": T.css("#__NEXT_DATA__").text().parse_json()["props"]["pageProps"]["slug"],
    "js_var": T.css("#boot").text().js_json("window.__INITIAL_STATE__")["currency"],
    "next_flight": T.next_flight(),
}

print(json.dumps(compile(schema, backend="lite").extract(html), indent=2))
