"""Portable formula and lexical scope contracts."""
from pathlib import Path
import runpy

import pytest

from oxide_parse import Plan, T, calc, compile, let_, to_ir, validate_ir, var


@pytest.mark.parametrize("fmt", ["json", "yaml", "toml", "python"])
def test_ordered_bindings_and_shadowing(fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")
    schema = let_({"z": T["tax"], "a": calc("$z * 2")}, {
        "row": T["prices"].map(let_({"z": T + var("z")}, calc("$z + $a"))),
        "tax": var("z"),
        "winner": T["prices"].min_by(calc("abs(. - $a)")),
        "filter": T["prices"].filter(T == var("a")),
    })
    plan = compile(schema, backend="json")
    assert not validate_ir(to_ir(schema), backend="json")
    loaded = Plan.loads(plan.dumps(fmt), fmt, backend="json")
    assert loaded.ir == plan.ir
    assert loaded.extract({"tax": 2, "prices": [1, 4]}) == {
        "row": [7, 10], "tax": 2, "winner": 4, "filter": [4],
    }


def test_loader_allows_named_builders():
    text = """from oxide_parse import calc, var, let_
schema = let_({"a": 2}, calc("$a * 3") + var("a"))"""
    assert Plan.loads(text, "python", backend="json").extract({}) == 8


@pytest.mark.parametrize("engine", ["scraper", "lite", "stream", "auto"])
def test_formula_on_record_values(engine):
    prices = T.css("li").map(T.text().float())
    schema = prices.let_({"average": T.calc("mean(.)")}, T.map(T.calc(". - $average")))
    # The stream backend captures named fields at the document root.
    plan = compile({"scores": schema}, backend=engine)
    assert plan.extract("<li>10</li><li>4</li>") == {"scores": [3, -3]}


@pytest.mark.parametrize("engine", ["lite", "scraper"])
def test_one_file_oklab_example(engine, tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples" / "09_portable_oklab.py"
    module = runpy.run_path(str(example))
    file = tmp_path / "palette.json"
    compile(module["schema"], backend=engine).dump(file)
    assert "closest_oklab" not in file.read_text(encoding="utf-8")
    plan = Plan.load(file, backend=engine)
    assert plan.extract(module["page"]) == "Berry"
    assert plan.extract(module["page"].replace("#dc143c", "#0088cc")) == "Ocean"
    assert plan.extract(module["page"].replace("#007acc", "#dd2244")) is None
    assert plan.extract(module["page"].replace("#dc143c", "bad-input")) is None
    pages = [module["page"], module["page"].replace("#dc143c", "#0088cc")] * 12
    assert plan.extract_batch(pages, threads=2) == ["Berry", "Ocean"] * 12


def test_slot_cleanup_on_error():
    record = T.let_({"first": T["x"], "second": T["y"].required()}, T.var("first"))
    plan = compile(T.map(record, on_error="null"), backend="json")
    assert plan.extract([{"x": 1}, {"x": 2, "y": 3}]) == [None, 2]


@pytest.mark.parametrize("op", ["calc", "xpath"])
def test_vm_primitives_and_lazy_branches(op):
    def expr(src):
        return T.calc(src) if op == "calc" else T.xpath(f"math:eval({src})")

    schema = [
        expr("let rgb = parse_int(color, 16); bitand(shr(rgb, 8), 255)"),
        expr("if(n >= 0, if(n == 0, 2, 1 / n), missing)"),
        expr("if(n != 0, 4, if(n < 1, 3, 7))"),
        expr("let x = cbrt(-8); hypot(3, x * x)"),
        expr("min(3, max(2, 1)) + clamp(8, 0, 5)"),
        expr("ln(exp(2)) + sin(0) + cos(0) + atan2(0, 1)"),
        expr("bitxor(bitor(shl(1, 3), 2), 3)"),
        expr("7 // 2 + 7 % 3 + idiv(9, 3) + mod(5, 2)"),
        expr("if(1 > 0, parse_int('010', 2), 1 / 0)"),
    ]
    assert compile(schema, backend="json").extract({"color": "#ff11aa", "n": 0}) == [17, 2, 3, 5, 7, 3, 9, 8, 2]


@pytest.mark.parametrize("src", [
    "sqrt(-1)", "clamp(3, 2, 1)", "ln(0)", "1 / 0", "0 % 0", "1 // 0", "shl(1, 64)",
    "shr(2, -1)", "bitand(2.5, 1)", "parse_int('ff', 1)", "parse_int('fg', 16)",
    "parse_int(missing, 16)", "exp(10000)",
])
def test_invalid_numeric_result_is_null(src):
    assert compile(T.calc(src), backend="json").extract({}) is None


@pytest.mark.parametrize("schema", [
    T.var("x"), T.calc("$x"), T.let_({"x": T.var("x")}, T.var("x")),
    T.let_({"x": 42}, T.var("x")) + T.var("x"),
    T.calc("let n=1; let n=2; n"), T.calc("if(1, 2)"), T.calc("let x=; 4"),
    T.calc("let a=1;" * 33 + "1"), T.calc("2+" * 70 + "2"),
    T.calc("unknown(1)"), T.calc("parse_int('5')"), T.calc("1"+" "*4100),
])
def test_invalid_formula_or_scope_is_caught_before_extraction(schema):
    errors = validate_ir({"score": schema}, backend="json")
    assert errors and "score" in errors[0]


def test_scope_name_validation():
    with pytest.raises(ValueError):
        T.let_({"bad-name": 2}, T)
    assert validate_ir({"pipe": [{"let": {"bindings": {}, "body": {"lit": 3}}}]})
