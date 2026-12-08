import json

from oxide_parse import T, compile

html = """
<html><body>
  <h1>All products</h1>
  <article class="product_pod">
    <h3><a href="catalogue/a-light_1000/index.html" title="A Light in the Attic">A Light in the ...</a></h3>
    <p class="price_color">£51.77</p>
  </article>
  <article class="product_pod">
    <h3><a href="catalogue/tipping_999/index.html" title="Tipping the Velvet">Tipping the Velvet</a></h3>
    <p class="price_color">£53.74</p>
  </article>
</body></html>
"""

schema = {
    "heading": T.css("h1").text(),
    "books": T.css(".product_pod").map(
        {
            "title": T.css("h3 a").attr("title"),
            "price": T.css(".price_color").text().price(),
            "url": T.css("h3 a").attr("href").url(),
        }
    ),
}

plan = compile(schema, backend="auto")
data = plan.extract(html, meta={"base_url": "https://books.toscrape.com/"})
print(f"engine={plan.engine}")
print(json.dumps(data, indent=2))
