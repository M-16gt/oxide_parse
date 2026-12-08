import json

from oxide_parse import T, coalesce, compile

html = """
<html>
  <head>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@graph": [
        {"@id": "#acme", "name": "Acme Audio"},
        {
          "@type": "Product",
          "name": "Studio Headphones",
          "brand": {"@id": "#acme"},
          "offers": {"price": "199.00", "availability": "https://schema.org/InStock"}
        }
      ]
    }
    </script>
  </head>
  <body>
    <div itemscope itemtype="https://schema.org/Offer"><meta itemprop="price" content="210.00"></div>
    <span class="price-fallback">$220.00</span>
  </body>
</html>
"""

ld = T.json_ld("Product", resolve_refs=True).at(0)
micro_price = T.microdata("Offer").at(0)["price"].float()
html_price = T.css(".price-fallback").text().float()

schema = {
    "brand": ld["brand"]["name"],
    "availability": ld["offers"]["availability"],
    "price": coalesce(ld["offers"]["price"].float(), micro_price, html_price),
}

print(json.dumps(compile(schema, backend="lite").extract(html), indent=2))
