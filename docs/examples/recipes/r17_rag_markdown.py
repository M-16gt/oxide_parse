from oxide_parse import T, compile

html = """
<html><body>
  <nav>Home | Shop | Login</nav>
  <article>
    <h1>Extraction Architecture</h1>
    <div class="ad">Sponsored banner</div>
    <p>See the <a href="https://example.org/spec">specification</a> for details.</p>
    <ul><li>Fast streaming</li><li>Clean Markdown</li></ul>
    <table><tr><th>Engine</th><th>Mode</th></tr><tr><td>stream</td><td>Zero-DOM</td></tr></table>
  </article>
  <aside>Related links</aside>
</body></html>
"""

schema = T.css("article").markdown(without=".ad")
print(compile(schema, backend="lite").extract(html))
