import json

from oxide_parse import T, compile

host_html = """
<div id="app">
  <iframe id="embed" srcdoc="<div class='badge'>Inside srcdoc</div>"></iframe>
</div>
"""

# Captured in browser via: document.querySelector("#widget").shadowRoot.innerHTML
open_shadow_html = '<span class="shadow-price">$42.00</span>'
# Captured in browser via: document.querySelector("#external").contentDocument.documentElement.outerHTML
frame_dom_html = "<html><body><h2>Frame Heading</h2></body></html>"

srcdoc_val = compile(T.css("#embed").attr("srcdoc").parse_html(T.css(".badge").text()), backend="lite").extract(host_html)
shadow_val = compile(T.css(".shadow-price").text().price(), backend="lite").extract(open_shadow_html)
frame_val = compile(T.css("h2").text(), backend="lite").extract(frame_dom_html)

print(json.dumps({"srcdoc": srcdoc_val, "shadow_root": shadow_val, "iframe": frame_val}, indent=2))
