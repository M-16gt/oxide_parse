"""Regression checks for pipeline context, extension bindings and numeric inputs."""
import pytest

from oxide_parse import Plan, T, compile, fn, to_ir, udf, unregister
from oxide_parse.extensions import _snapshot
from oxide_parse.ir_spec import validate_structure
from oxide_parse.routing import derive_match_spec_from_ir


@fn
def diff(a, b):
    return (a - b) ** 2


@pytest.fixture
def scale():
    @udf("review:scale")
    def multiply(value, k):
        return value * k

    try:
        yield multiply
    finally:
        unregister("review:scale")


def test_outer_context_rejected_only_at_capture_boundary(scale):
    for expr, expected in [
        (diff(T.text().int(), 5) + T.int(), 35),
        (T.text().int() + T.int(), 20),
        (scale(T.text().int(), 2) + T.int(), 30),
        (T.attr("missing").default(T.int()), 10),
        (T.text().int() == T.int(), True),
    ]:
        schema = {"a": T.css("b").map(expr)}
        for engine in ("lite", "scraper", "auto"):
            plan = compile(schema, backend=engine)
            assert plan.engine != "stream"
            assert plan.extract("<b>10</b>") == {"a": [expected]}
        with pytest.raises(Exception, match="outer DOM context"):
            compile(schema, backend="stream")
    captured = T.css("b").text().split(",").map(T.int() + T.int())
    assert compile({"v": captured}, backend="stream").extract("<b>1,2</b>") == {"v": [2, 4]}


@pytest.mark.parametrize("engine", ["stream", "auto", "scraper", "lite"])
def test_null_skips_extension_and_default_runs(scale, engine):
    plan = compile({"out": scale(T.css(".missing").text().int(), 2).default(7)}, backend=engine)
    assert plan.extract("<p>no value</p>") == {"out": 7}


def test_null_skips_remaining_args(scale):
    schema = scale(T["missing"], T["also_missing"].required()).default(42)
    assert compile(schema, backend="json").extract({}) == 42


def test_pinned_udf_in_copies_and_router(scale):
    expr = scale(T.css("b", adaptive="price").text().int(), 3)
    plan = compile({"value": expr}, backend="lite")
    assert derive_match_spec_from_ir(plan.ir).required_css == ("b",)
    assert derive_match_spec_from_ir(to_ir(diff(T.css("p").text().int(), 5))).root_css == "p"
    assert _snapshot({"lit": {"call": {"fn": "review:scale"}}}) is None
    unregister("review:scale")
    assert plan.with_selectors({"price": "i"}).extract("<i>4</i>") == {"value": 12}
    assert plan.extract_or_repair("<b>3</b>", contract={}).data == {"value": 9}


@pytest.mark.parametrize("line", [
    "y=x+1; return int(y,16)", "x=x+1; return int(x,16)",
    "return int((x+1).removeprefix('#'),16)", "return int(x.removeprefix('#'),16.0)",
])
def test_reject_non_input_hex(line):
    with pytest.raises(ValueError):
        Plan.from_python("@fn\ndef f(x): " + line + "\nschema=f(T)", backend="json")


def test_structural_int_base():
    ir = to_ir(diff(T, 1))
    spec = ir["defs"]["diff"]
    spec["body"] = [[["y"], ["+", "a", 1]]]
    for target, base in [("y", 16), ("a", 16.0), ("a", 1)]:
        spec["result"] = ["int", target, base]
        assert validate_structure(ir)
