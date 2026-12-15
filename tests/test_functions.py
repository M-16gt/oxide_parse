"""Portable functions, expression syntax and loader boundaries."""
import math
from pathlib import Path
import runpy

import pytest

from oxide_parse import Plan, T, compile, decompile, fn, to_ir, validate_ir


@fn
def sq_diff(a: float, b: float) -> float:
    d = a - b
    return d * d


@fn
def channels(x):
    return (x >> 8) & 255, x & 255


@fn
def packed(x):
    hi, lo = channels(int(x, 16))
    return ((hi << 8) | lo) ^ 1


@fn
def bounded(x):
    return max(0, min(1, x)) if 0 <= x <= 1 else -1


@fn
def numeric(x):
    return math.hypot(x, 4) + math.sqrt(abs(x)) + math.log(math.exp(x)) + math.atan2(0, 1)


def test_call_python_or_dsl():
    assert sq_diff(2, 5) == 9
    assert packed("abc") == 0xabd
    assert channels(513) == (2, 1)
    schema = {"p": T["color"].pipe(packed), "parts": channels(T["num"]), "v": numeric(T["n"])}
    plan = compile(schema, backend="json")
    assert plan.extract({"color": "abc", "num": 513, "n": 3}) == {
        "p": 0xabd, "parts": [2, 1], "v": pytest.approx(numeric(3)),
    }
    assert not validate_ir(plan.ir, backend="json")
    assert list(plan.ir["defs"]).count("channels") == 1


@pytest.mark.parametrize("fmt", ["json", "toml", "yaml", "python"])
def test_portable_fn_roundtrip(fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")
    schema = T["offers"].min_by(sq_diff(T["price"], T.root()["budget"]), unique=True)["id"]
    plan = compile(schema, backend="json")
    assert "hoisted" in plan.explain()
    assert plan.to_python().count("@fn") == 1
    assert "def sq_diff(" in plan.to_python()
    assert "sq_diff(T" in plan.to_python()
    restored = Plan.loads(plan.dumps(fmt), fmt, backend="json")
    assert restored.ir == plan.ir
    rows = [{"price": 6, "id": "a"}, {"price": 10, "id": "b"}]
    for budget, expected in [(6, "a"), (10, "b"), (8, None)]:
        assert restored.extract({"offers": rows, "budget": budget}) == expected


@pytest.mark.parametrize("engine", ["lite", "scraper", "stream", "auto"])
def test_captured_value_parity(engine):
    schema = {
        "a": T.css("li").map(T.text().float().pipe(sq_diff, 5)),
        "b": T.css("li").map(T.text().float()).map(bounded(T)),
    }
    assert compile(schema, backend=engine).extract("<li>2</li><li>0.5</li>") == {
        "a": [9, 20.25], "b": [-1, 0.5],
    }


def test_loop_context_and_tuple_result():
    plan = compile({
        "max": T["xs"].max_by(sq_diff(T, T.root()["n"])),
        "map": T["xs"].map(sq_diff(T, T.index())),
        "filter": T["xs"].filter(sq_diff(T, T.root()["n"])),
        "inner": T["xs"].map(T.let_({"k": T.index()}, sq_diff(T, T.var("k")))),
    }, backend="json")
    assert plan.extract({"n": 1, "xs": [1, 3]}) == {"max": 3, "map": [1, 4], "filter": [3], "inner": [1, 4]}


def test_fn_oklab():
    m = runpy.run_path(str(Path(__file__).resolve().parents[1] / "examples/09_portable_oklab.py"))
    plan = compile(m["schema"], backend="lite")
    assert len(plan.ir["defs"]) == 3
    assert plan.to_python().count("@fn") == 3
    for fmt in ("python", "json", "toml"):
        loaded = Plan.loads(plan.dumps(fmt), fmt, backend="lite")
        assert loaded.ir == plan.ir
        assert loaded.extract(m["page"]) == "Berry"
    assert plan.extract(m["page"].replace("#dc143c", "#f00")) is None
    assert plan.extract(m["page"].replace("#007acc", "#f00")) == "Berry"
    assert m["oklab_dist2"]("#dc143c", "#dd2244") == m["oklab_dist2"]("dc143c", "dd2244")
    assert m["oklab_dist2"]("ffffff", "000000") == pytest.approx(1, abs=1e-6)


@pytest.mark.parametrize("source", [
    "return open(x)", "return __import__('os')", "return x.__class__", "return math.__dict__",
    "return f(x)", "return (lambda: 1)()", "while x: pass", "return unknown(x)",
])
def test_loader_rejects_unsupported_code(source):
    code = "from oxide_parse import fn, T\n@fn\ndef f(x):\n    " + source + "\nschema = f(T)"
    with pytest.raises(ValueError):
        Plan.loads(code, "python", backend="json")


def test_no_recursive_functions_or_untrusted_names():
    ir = to_ir(sq_diff(T, 1))
    ir["defs"]["sq_diff"]["result"] = ["@sq_diff", "a", "b"]
    assert validate_ir(ir, backend="json")
    with pytest.raises(ValueError):
        decompile(ir)
    ir["defs"] = {"bad()": {}}
    with pytest.raises(ValueError):
        decompile(ir)


@pytest.mark.parametrize("src, expected", [
    ("a-b", 7), ("let x = 5; x-1", 4), ("let x = 5; x-0.5", 4.5),
    ("+1.5e-3 + 1E+1;", 10.0015), ("let x=1; x;", 1),
    ("if(a>b and b>1,1,0)", 1), ("0 and 1/0", 0), ("1 or missing", 1),
    ("parse_int('#-ff',16)", None), ("parse_int('#+ff',16)", None),
    ("parse_int('0x-ff',16)", None), ("parse_int('-0xff',16)", -255),
])
def test_calc_review(src, expected):
    plan = compile(T.calc(src), backend="json")
    assert plan.extract({"a": 10, "b": 3}) == expected
    assert "calc(" in plan.explain()


@pytest.mark.parametrize("engine", ["lite", "scraper"])
def test_null_input_does_not_hide_lexical_values(engine):
    schema = T.css_one(".missing").let_({"a": 2}, [T.var("a") * 3, T.calc("$a * 3"), T.calc("."), T.calc("x")])
    assert compile(schema, backend=engine).extract("<p></p>") == [6, 6, None, None]


def test_legacy_xpath_hyphen():
    assert compile(T.xpath("math:eval(unit-price - rebate)"), backend="json").extract({"unit-price": 7, "rebate": 2}) == 5


def test_qualified_fn_and_undefined_calls():
    code = "import oxide_parse as op\n@op.fn\ndef square(x): return x*x\nschema = square(op.T)"
    assert Plan.loads(code, "python", backend="json").extract(3) == 9
    ir = to_ir(sq_diff(T, 1))
    ir["defs"] = {"other": ir["defs"]["sq_diff"]}
    with pytest.raises(ValueError, match="undefined"):
        decompile(ir)


def test_exported_definitions_do_not_alias_original_functions():
    expr = sq_diff(T, 1)
    first = to_ir(expr)
    first["defs"]["sq_diff"]["body"].clear()
    assert compile(expr, backend="json").extract(3) == 4
    assert to_ir(expr)["defs"]["sq_diff"]["body"]


@pytest.mark.parametrize("broken", ["a", {}, [], [["x", 1]], [[[], 1]]])
def test_bad_assignments_are_rejected(broken):
    ir = to_ir(sq_diff(T, 1))
    ir["defs"]["sq_diff"]["body"] = broken
    assert validate_ir(ir, backend="json")
    with pytest.raises(ValueError):
        decompile(ir)


def test_error_does_not_poison_loop_cache():
    expr = T["rows"].map(sq_diff(T["x"].required(), T.root()["goal"]), on_error="null")
    plan = compile(expr, backend="json")
    assert plan.extract({"rows": [{}, {"x": 7}, {"x": 3}], "goal": 6}) == [None, 1, 9]


def test_subplan_can_resolve_functions():
    expr = T["page"].parse_html(sq_diff(T.css("b").text().float(), 5))
    assert compile(expr, backend="json").extract({"page": "<b>7</b>"}) == 4


@fn
def logic(x, y, z):
    return (x and y) or z, not x, 1 if x and y and not z else 0


@fn
def arities(x, y, z):
    return min(x, y, z), max(x, y, z), math.log(x, 10), int(y), round(z)


def test_review_fixes():
    assert repr(sq_diff(T["a"], T["b"])) == "sq_diff(T.key('a'), T.key('b'))"
    ir = to_ir(sq_diff(T, 5))
    assert "import math" not in decompile(ir)
    ir["schema"]["pipe"].insert(0, {"key": "a"})
    assert "must start" in str(validate_ir(ir, backend="json"))
    with pytest.raises(Exception, match="must start"):
        Plan.from_ir(ir, backend="json")
    with pytest.raises(ValueError, match="must start"):
        decompile(ir)


def test_bool_arity_and_strict_hex():
    for func, args in [(logic, (2, 3, 0)), (logic, (0, 2, 4)), (arities, (100, -2.9, 2.5))]:
        plan = compile(func(T["x"], T["y"], T["z"]), backend="json")
        loaded = Plan.loads(plan.to_python(), "python", backend="json")
        assert loaded.ir == plan.ir
        assert loaded.extract(dict(zip("xyz", args))) == pytest.approx([float(v) for v in func(*args)])
    plan = compile(packed(T["value"]), backend="json")
    assert "removeprefix" not in plan.to_python()
    assert plan.extract({"value": "#abc"}) is None
    assert plan.extract({"value": "abc"}) == packed("abc")
    with pytest.raises(ValueError, match="round expects"):
        Plan.loads("@fn\ndef f(x): return round(x, 2)\nschema=f(T)", "python", backend="json")
