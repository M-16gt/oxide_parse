"""Value formulas use the existing XPath string and the existing plan codecs."""
import pytest

from oxide_parse import OxideParseError, Plan, T, compile, to_ir, validate_ir


@pytest.mark.parametrize("engine", ["lite", "scraper", "stream", "auto"])
def test_formula_on_captured_rows(engine):
    rows = T.css("li").map({"price": T.text().float(), "qty": T.attr("data-qty").int()})
    amounts = rows.map(T.xpath("math:eval(price * qty * (1 - 0.2))"))
    html = '<li data-qty="3">$10</li><li data-qty="2">$5</li>'
    plan = compile({"amounts": amounts, "total": amounts.xpath("math:eval(sum(.))")}, backend=engine)
    assert plan.extract(html) == {"amounts": [24, 8], "total": 32}
    assert "math:eval" in plan.explain() or plan.engine == "stream"


@pytest.mark.parametrize("fmt", ["json", "python", "yaml", "toml"])
def test_formula_round_trip_with_existing_codecs(fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")
    schema = T["rows"].map(T.xpath("math:eval(sqrt(x * x + y * y))").default(-1))
    plan = compile(schema, backend="json")
    restored = Plan.loads(plan.dumps(fmt), fmt, backend="json")
    assert restored.ir == to_ir(schema)
    assert restored.extract({"rows": [{"x": 3, "y": 4}, {"x": 1}, None]}) == [5, -1, -1]


def test_population_stddev_and_mean_are_stable_for_large_offsets():
    plan = compile({
        "mean": T.xpath("math:eval(mean(values))"),
        "deviation": T.xpath("math:eval(stddev(values))"),
    }, backend="json")
    offset = 10**12
    assert plan.extract({"values": [offset - 1, offset, offset + 1]}) == {
        "mean": offset, "deviation": pytest.approx((2 / 3) ** 0.5),
    }
    assert plan.extract({"values": [2]}) == {"mean": 2, "deviation": 0}
    assert plan.extract({"values": []}) == {"mean": None, "deviation": None}


def test_formula_aggregates_and_nulls():
    schema = {
        "score": T["values"].xpath("math:eval((max(.) - mean(.)) div stddev(.))"),
        "sum": T["values"].xpath("math:eval(sum(.))"),
        "empty": T["missing"].xpath("math:eval(42)").default(9),
        "rate": T.xpath("math:eval(cost div units)").default(0),
    }
    plan = compile(schema, backend="json")
    assert plan.extract({"values": [1, 2, 3], "cost": 6, "units": 2}) == {
        "score": pytest.approx((3 / 2) ** 0.5), "sum": 6, "empty": 9, "rate": 3,
    }
    for values, total in [([], 0), ([7, 7], 14), ([1, None], None)]:
        assert plan.extract({"values": values, "units": 0, "cost": 3}) == {
            "score": None, "sum": total, "empty": 9, "rate": 0,
        }


def test_existing_stored_xpath_and_hyphenated_names_still_work():
    legacy = Plan.loads('{"pipe":[{"xpath":"//li/text()"}]}', "json")
    assert legacy.extract("<li>A</li><li>B</li>") == ["A", "B"]
    plan = compile(T.xpath("math:eval(unit-price - rebate)"), backend="json")
    assert plan.extract({"unit-price": 7, "rebate": 2}) == 5


def test_numeric_operators_and_list_fields():
    plan = compile({
        "calc": T["value"].xpath("math:eval(pow(-., 2) mod 7 + abs(-2) * 3)"),
        "round": T.xpath("math:eval(round(-1.5) + floor(1.8) + ceiling(1.1))"),
        "len": T.xpath("math:eval(count(items))"),
        "low": T.xpath("math:eval(min(items))"),
        "overflow": T.xpath("math:eval(pow(10, 400))"),
    }, backend="json")
    assert plan.extract({"value": 4, "items": [1, 2, None]}) == {
        "calc": 8, "round": 2, "len": 3, "low": None, "overflow": None,
    }


def test_formula_domains_and_error_path():
    plan = compile(T["x"].map(T.xpath("math:eval(sqrt(.))")), backend="json")
    assert plan.extract({"x": [0, 4, -1, None]}) == [0, 2, None, None]
    strict = compile({"v": T["x"].map(T.xpath("math:eval(1 div .)").required())}, backend="json")
    with pytest.raises(OxideParseError, match=r"\$\.v\[1\]"):
        strict.extract({"x": [2, 0]})


@pytest.mark.parametrize("body", [
    "sum(1)", "unknown(.)", "sqrt(1, 2)", "//x", "1 +", "x[1]", "1+" * 70 + "1", "1+" * 5000 + "1",
])
def test_formula_is_checked_at_compile_time(body):
    errors = validate_ir({"amount": T.xpath(f"math:eval({body})")}, backend="json")
    assert errors and "amount" in errors[0] and "math:eval" in errors[0]
