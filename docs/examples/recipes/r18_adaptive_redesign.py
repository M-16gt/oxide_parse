import json

from oxide_parse import T, compile

v1_html = '<div><h2 class="title">Desk Lamp</h2><span class="price">$39.00</span></div>'
v2_html = '<div><h2 class="heading">Desk Lamp</h2><strong class="cost">$39.00</strong></div>'

# 1. Learn reference fingerprints on v1, then survive layout rename on v2 at threshold=0.35.
relocating_plan = compile(
    {
        "title": T.css(".title", adaptive="title", threshold=0.35).text(),
        "price": T.css(".price", adaptive="price", threshold=0.35).text().float(),
    },
    backend="lite",
)
_ = relocating_plan.extract(v1_html)
relocated = relocating_plan.extract(v2_html)

# 2. Strict threshold rejects uncertain matches cleanly and yields a repair request payload.
strict_plan = compile({"price": T.css(".price", adaptive="strict_price", threshold=0.95).text()}, backend="lite")
_ = strict_plan.extract(v1_html)
req = strict_plan.repair_request(v2_html)

print(json.dumps({"relocated_v2": relocated, "strict_miss_key": req["misses"][0]["key"]}, indent=2))
