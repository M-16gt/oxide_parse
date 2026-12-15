"""Numeric keys keep the selected item intact, including DOM nodes."""
import math

import pytest

from oxide_parse import OxideParseError, Plan, T, compile, decompile, to_ir, validate_ir


@pytest.mark.parametrize("engine", ["lite", "scraper", "auto"])
def test_nearest_product_keeps_the_node_and_ignores_missing_scores(engine):
    target = T.root().css_one("h1").style("--size").len()
    distance = (target - T.style("--size").len()) ** 2
    choice = T.css("li").visible().min_by(distance, unique=True)
    plan = compile(choice.attr("data-id"), backend=engine)
    products = (
        '<li data-id="missing"></li><li style="display:none;--size:xxx"></li>'
        '<li data-id="a" style="--size:x"></li><li data-id="b" style="--size:xxx"></li>'
    )
    assert plan.extract('<h1 style="--size:xxx"></h1>' + products) == "b"
    assert plan.extract('<h1 style="--size:xx"></h1>' + products) is None
    assert plan.extract('<h1 style="--size:x"></h1>' + products) == "a"
    assert plan.extract(products) is None
    assert plan.extract("<h1></h1>" + products) is None


@pytest.mark.parametrize("engine", ["lite", "scraper"])
def test_root_cache_does_not_capture_item_index_or_rhs(engine):
    base = T.root().css_one("h1").text().int()
    rows = T.css("li")
    plan = compile({
        "totals": rows.map(base + T.text().int() + T.index()),
        "matches": rows.filter(base == T.text().int()).map(T.text()),
        "last": rows.max_by(T.index()).text(),
        "index": rows.map(T.root().index()),
    }, backend=engine)
    assert plan.extract("<h1>2</h1><li>2</li><li>5</li>") == {
        "totals": [4, 8], "matches": ["2"], "last": "5", "index": [0, 1],
    }


@pytest.mark.parametrize("engine", ["stream", "auto", "lite", "scraper"])
def test_materialized_records_and_arithmetic_in_stream_tails(engine):
    rows = T.css("li").map({"n": T.text().int(), "id": T.attr("id")})
    schema = {
        "lowest": rows.min_by((T["n"] - 4).abs())["id"],
        "highest": rows.max_by(-T["n"], unique=True)["id"],
        "sizes": rows.map(T.len() + T["id"].len()),
        "scores": rows.map((10 - T["n"] * 2) / 2),
    }
    html = '<li id="a">2</li><li id="bb">5</li>'
    assert compile(schema, backend=engine).extract(html) == {
        "lowest": "bb", "highest": "a", "sizes": [3, 4], "scores": [3, 0],
    }


@pytest.mark.parametrize("method,better", [("min_by", 1), ("max_by", 3)])
def test_json_ties_reset_after_better_item(method, better):
    select = getattr(T, method)
    loose = compile(select(T["n"]), backend="json")
    strict = compile(select(T["n"], unique=True), backend="json")
    tied = [{"n": 2, "id": 1}, {}, {"n": 2, "id": 2}]
    winner = {"n": better, "id": 3}
    assert loose.extract(tied) == tied[0]
    assert strict.extract(tied) is None
    assert strict.extract(tied + [winner]) == winner
    assert strict.extract([winner] + tied) == winner
    assert strict.extract([]) is None
    assert strict.extract([{}, {"n": None}]) is None
    assert strict.extract([{"n": None}, winner]) == winner


def test_arithmetic_zero_is_an_integer():
    n, zero = T["n"], T["zero"]
    result = compile([-zero, n * 0, 0 / n, zero / n, zero.abs()], backend="json").extract({"n": -5, "zero": 0})
    assert result == [0] * 5
    assert all(type(value) is int for value in result)


@pytest.mark.parametrize("engine", ["lite", "scraper"])
def test_xpath_negative_zero_keeps_its_sign(engine):
    result = compile(T.xpath("round(-0.25)"), backend=engine).extract("<p>x</p>")
    assert isinstance(result, float) and result == 0
    assert math.copysign(1, result) == -1


def test_lengths_nulls_and_arithmetic():
    x = T["n"]
    plan = compile({
        "ops": [2 + x, x - 2, 10 - x, 3 * x, 9 / x, x / 4, x ** 2, 2 ** x, -x, abs(-x)],
        "lengths": [T[k].len() for k in ("text", "array", "obj", "missing", "null")],
        "count": T["missing"].count(),
        "null": [x + T["missing"], -T["missing"], T["missing"].abs(), 2 ** T["missing"]],
    }, backend="json")
    data = {"n": 2, "text": "a\u0431\U0001f34e", "array": [1], "obj": {"a": 0, "b": 1}, "null": None}
    assert plan.extract(data) == {
        "ops": [4, 0, 8, 6, 4.5, 0.5, 4, 4, -2, 2],
        "lengths": [3, 1, 2, None, None], "count": 0, "null": [None] * 4,
    }


@pytest.mark.parametrize("fmt", ["json", "yaml", "toml", "python"])
def test_arithmetic_round_trip(fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")
    n = T["n"]
    schema = T.min_by((-((-2) ** n + (4 / n) - (8 - n) * 2)).abs(), unique=True)
    assert not validate_ir(to_ir(schema), backend="json")
    plan = compile(schema, backend="json")
    restored = Plan.loads(plan.dumps(fmt), fmt, backend="json")
    assert restored.ir == to_ir(schema)
    assert restored.extract([{"n": 1}, {"n": 2}]) == {"n": 2}


def test_css_one_and_key_validation():
    assert to_ir(T.css_one("h1")) == to_ir(T.css("h1").one())
    assert "T.css_one('h1')" in decompile(to_ir(T.css_one("h1")))
    assert validate_ir({"pipe": [{"min_by": {"unique": True}}]})
    with pytest.raises(TypeError):
        T.min_by(T, unique=1)
    with pytest.raises(OxideParseError, match=r"rows\[1\]"):
        compile({"rows": T.min_by(T["n"])}, backend="json").extract([{"n": 1}, {"n": "bad"}])


def test_python_loader_does_not_evaluate_literal_math():
    with pytest.raises(ValueError, match="unsupported binary operator"):
        Plan.loads("schema = 2 ** 100", "python", backend="json")


@pytest.mark.parametrize("engine", ["lite", "scraper"])
def test_nested_product_fragment_reads_only_selected_handler(engine):
    import json

    target = T.root().css_one("div:not([onclick])").style("data-attr").len()
    schema = (
        T.css_one("script").text().js_string('document.getElementById("content").innerHTML')
        .parse_html(
            T.css("[onclick]").visible()
            .min_by((target - T.style("data-attr").len()) ** 2, unique=True)
            .attr("onclick").js_call().arg(2)
        ).required()
    )
    fragment = (
        '<div style="data-attr:xxx"></div>'
        '<i style="data-attr:x" onclick="invalid"></i>'
        '<i style="data-attr:xxx" onclick="show(1, 2, &quot;book&quot;)"></i>'
        '<i style="data-attr:xxx;display:none" onclick="invalid"></i>'
    )
    page = '<script>document.getElementById("content").innerHTML = ' + json.dumps(fragment) + ';</script>'
    plan = compile(schema, backend=engine)
    assert plan.extract(page) == "book"
    assert Plan.loads(plan.dumps("python"), "python", backend=engine).extract(page) == "book"
    with pytest.raises(OxideParseError, match="required"):
        plan.extract(page.replace("display:none", "display:block"))
