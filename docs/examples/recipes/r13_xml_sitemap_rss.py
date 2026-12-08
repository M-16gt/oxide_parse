import json

from oxide_parse import T, compile, follow

XML_DOCS = {
    "https://shop.test/sitemap.xml": """<?xml version="1.0" encoding="utf-8"?>
    <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://shop.test/sitemap-products.xml</loc></sitemap>
    </sitemapindex>""",
    "https://shop.test/sitemap-products.xml": """<?xml version="1.0" encoding="utf-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://shop.test/item/42</loc></url>
    </urlset>""",
}

rss_xml = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel><item>
    <title>Release Notes</title>
    <content:encoded><![CDATA[<p>Highlights: <b>faster streaming</b></p>]]></content:encoded>
  </item></channel>
</rss>"""

sitemap_schema = T.xpath("//*[local-name()='sitemap']/*[local-name()='loc']/text()").map(
    follow(T, T.xpath("//*[local-name()='url']/*[local-name()='loc']/text()"), format="xml")
)
rss_schema = {
    "title": T.xpath("//item/title/text()").at(0),
    "highlight": T.xpath("//*[local-name()='encoded']/text()").at(0).parse_html(T.css("b").text()),
}

urls = compile(sitemap_schema, backend="xml").extract(
    XML_DOCS["https://shop.test/sitemap.xml"],
    fetch=lambda url, **_: XML_DOCS[url],
)
feed = compile(rss_schema, backend="xml").extract(rss_xml)
print(json.dumps({"sitemap_urls": urls, "feed_item": feed}, indent=2))
