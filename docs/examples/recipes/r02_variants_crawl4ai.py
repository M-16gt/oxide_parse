import json

from oxide_parse import Plan, T, compile, migrate

html = """
<div class="product">
  <h2>Running Shoe</h2>
  <div class="variant"><span class="color">Blue</span><span class="size">42</span><span class="price">$89.00</span></div>
  <div class="variant"><span class="color">Black</span><span class="size">43</span><span class="price">$94.50</span></div>
</div>
"""

nested_schema = T.css(".product").map(
    {
        "name": T.css("h2").text().strip(),
        "variants": T.css(".variant").map(
            {
                "color": T.css(".color").text(),
                "size": T.css(".size").text().int(),
                "price": T.css(".price").text().float(),
            }
        ),
    }
)
css_ir = migrate.from_crawl4ai(
    {
        "baseSelector": ".variant",
        "fields": [
            {"name": "color", "selector": ".color", "type": "text"},
            {"name": "size", "selector": ".size", "type": "text"},
        ],
    }
)
xpath_ir = migrate.from_crawl4ai(
    {
        "baseSelector": "//div[@class='variant']",
        "fields": [{"name": "price", "selector": "./span[@class='price']", "type": "text"}],
    },
    kind="xpath",
)

print(
    json.dumps(
        {
            "nested": compile(nested_schema, backend="lite").extract(html),
            "migrated_css": Plan.from_ir(css_ir).extract(html),
            "migrated_xpath": Plan.from_ir(xpath_ir).extract(html),
        },
        indent=2,
    )
)
