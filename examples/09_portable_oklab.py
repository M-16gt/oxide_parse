"""Save a portable color matcher. Input: six hex digits with an optional #."""
from pathlib import Path

from oxide_parse import Plan, T, compile, fn


@fn
def srgb_lin(rgb: int, shift: int) -> float:
    c = ((rgb >> shift) & 255) / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


@fn
def oklab_lms(color: str) -> tuple[float, float, float]:
    rgb = int(color.removeprefix("#"), 16)
    r, g, b = srgb_lin(rgb, 16), srgb_lin(rgb, 8), srgb_lin(rgb, 0)
    # All three channels are nonnegative. This also supports Python 3.9 and 3.10.
    return (
        (0.4122214708*r + 0.5363325363*g + 0.0514459929*b) ** (1/3),
        (0.2119034982*r + 0.6806995451*g + 0.1073969566*b) ** (1/3),
        (0.0883024619*r + 0.2817188376*g + 0.6299787005*b) ** (1/3),
    )


@fn
def oklab_dist2(color: str, target: str) -> float:
    l1, m1, s1 = oklab_lms(color)
    l2, m2, s2 = oklab_lms(target)
    dl, dm, ds = l1 - l2, m1 - m2, s1 - s2
    lightness = 0.2104542553 * dl + 0.793617785 * dm - 0.0040720468 * ds
    a = 1.9779984951 * dl - 2.428592205 * dm + 0.4505937099 * ds
    b = 0.0259040371 * dl + 0.7827717662 * dm - 0.808675766 * ds
    return lightness * lightness + a * a + b * b


hex6 = r"^#?([0-9a-fA-F]{6})$"
target = T.root().css_one("main").attr("data-color").regex(hex6, 1)
color = T.attr("data-color").regex(hex6, 1)
schema = T.css("li").min_by(oklab_dist2(color, target), unique=True).text()
page = """<main data-color="#dc143c">
  <li data-color="#007acc">Ocean</li><li data-color="#dd2244">Berry</li>
</main>"""

if __name__ == "__main__":
    path = Path("palette.json")
    compile(schema, backend="lite").dump(path)
    print(Plan.load(path).extract(page))  # Berry
