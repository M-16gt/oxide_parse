"""Named Rust algorithms consume extracted values through the existing XPath step."""
import pytest

from oxide_parse import OxideParseError, Plan, T, compile, to_ir, validate_ir


CALL = "rust:call('weighted_stats_v1')"
ROWS = [{"value": 1, "weight": 1}, {"value": 3, "weight": 3}]


@pytest.mark.parametrize("fmt", ["json", "python", "yaml", "toml"])
def test_stored_algorithm_uses_existing_xpath_and_key_steps(fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")
    schema = T["rows"].xpath(CALL)["mean"]
    ir = {"pipe": [{"key": "rows"}, {"xpath": CALL}, {"key": "mean"}]}
    assert to_ir(schema) == ir
    plan = compile(schema, backend="json")
    restored = Plan.loads(plan.dumps(fmt), fmt, backend="json")
    assert restored.ir == plan.ir == ir
    assert restored.extract({"rows": ROWS}) == 2.5


@pytest.mark.parametrize("backend", ["stream", "lite", "scraper", "auto"])
def test_algorithm_consumes_html_rows_and_feeds_formula(backend):
    rows = T.css("li").map({"value": T.text().float(), "weight": T.attr("data-w").int()})
    stats = rows.xpath(CALL)
    plan = compile({"stats": stats, "total": stats.xpath("math:eval(mean * weight)")}, backend=backend)
    html = '<li data-w="1">1</li><li data-w="3">3</li>'
    assert plan.extract(html) == {
        "stats": {"mean": 2.5, "stddev": pytest.approx(0.75 ** 0.5), "weight": 4},
        "total": 10,
    }


def test_large_baseline_keeps_the_intermediate_mean_between_floats():
    base = 2 ** 53
    rows = [{"value": base + d, "weight": 1} for d in (0, 2, 4)]
    plan = compile(T["rows"].xpath(CALL), backend="json")
    for ordered in (rows, rows[::-1]):
        stats = plan.extract({"rows": ordered})
        assert stats["mean"] == base + 2
        assert stats["stddev"] == pytest.approx((8 / 3) ** 0.5, rel=1e-14)


def test_jsonl_algorithm_keeps_errors_and_weights_local_to_each_record():
    plan = compile({"stats": T["rows"].xpath(CALL).required()}, backend="json")
    lines = [
        '{"rows":[{"value":10,"weight":1},{"value":14,"weight":1},{"value":100,"weight":0}]}',
        "",
        '{"rows":[]}',
        '{"rows":[{"value":-3.5,"weight":0.5}]}',
    ]
    results, failures = plan.extract_jsonl(iter(lines), errors="collect")
    assert results == [
        {"stats": {"mean": 12, "stddev": 2, "weight": 2}},
        None,
        {"stats": {"mean": -3.5, "stddev": 0, "weight": 0.5}},
    ]
    assert [(f["index"], f["line"]) for f in failures] == [(1, 3)]
    assert "$.stats" in failures[0]["message"]


@pytest.mark.parametrize("rows", [
    None, [], {}, [None], [{"value": 1}], [{"weight": 1}],
    [{"value": "1", "weight": 1}], [{"value": 1, "weight": True}],
    [{"value": 1, "weight": 0}], [*ROWS, {"value": 5, "weight": -1}],
])
def test_invalid_samples_use_standard_null_and_default_semantics(rows):
    stats = T["rows"].xpath(CALL)
    plan = compile({"raw": stats, "fallback": stats.default("missing")}, backend="json")
    assert plan.extract({"rows": rows}) == {"raw": None, "fallback": "missing"}


def test_required_algorithm_reports_failing_group():
    plan = compile({"groups": T["groups"].map(T.xpath(CALL).required())}, backend="json")
    with pytest.raises(OxideParseError, match=r"\$\.groups\[1\]"):
        plan.extract({"groups": [ROWS, []]})


def test_stored_unknown_algorithm_is_not_a_source_path():
    saved = """{"pipe":[{"xpath":"rust:call('../module.rs')"}]}"""
    with pytest.raises(OxideParseError, match="rust:call"):
        Plan.loads(saved, "json", backend="json")


def test_quoted_name_and_borrowed_records_in_second_map():
    rows = T["groups"].map(T["records"])
    schema = rows.map(T.xpath(' rust:call ( "weighted_stats_v1" ) ')["mean"])
    plan = compile(schema, backend="json")
    assert plan.extract({"groups": [{"records": ROWS}, {}, {"records": []}]}) == [2.5, None, None]


@pytest.mark.parametrize("expression", [
    "rust:call('unknown_v1')",
    "rust:call()",
    "rust:call(weighted_stats_v1)",
    "rust:call('weighted_stats_v1', .)",
    "rust:call('weighted_stats_v1'",
    "rust:call('weighted_stats_v1') + 1",
    "rust:call('" + "x" * 4096 + "')",
])
def test_unknown_or_malformed_call_fails_at_compile_time(expression):
    schema = {"score": T["rows"].xpath(expression)}
    with pytest.raises(OxideParseError) as error:
        compile(schema, backend="json")
    assert "$.score" in str(error.value) and "rust:call" in str(error.value)
    errors = validate_ir(schema, backend="json")
    assert errors and "$.score" in errors[0] and "rust:call" in errors[0]
