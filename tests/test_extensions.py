"""Extension dispatch, portable references and isolation of trusted callbacks."""
import pytest
import oxide_parse as op
from oxide_parse import Plan, T, compile, fn, udf


@fn
def distance(x, y):
    return abs(x - y)


@pytest.fixture
def scale():
    @udf("shop:scale")
    def scale(value, factor):
        return value * factor

    try:
        yield scale
    finally:
        op.unregister("shop:scale")


@pytest.mark.parametrize("engine", ["lite", "scraper", "stream", "auto"])
def test_udf_parity_and_batch(engine, scale):
    assert scale(3, 4) == 12
    expr = T.css("b").map(scale(T.text().int(), 3))
    assert op.to_ir(expr) == op.to_ir(T.css("b").map(T.text().int().call("shop:scale", 3)))
    plan = compile({"items": expr}, backend=engine)
    doc = "<b>4</b><b>2</b>"
    assert plan.extract_batch([doc] * 40, threads=2) == [{"items": [12, 6]}] * 40
    assert plan.extract(doc) == {"items": [12, 6]}


@pytest.mark.parametrize("fmt", ["json", "yaml", "toml", "python"])
def test_roundtrip_and_lifetime(scale, fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")
    expr = T["rows"].map(distance(scale(T["x"], T.root()["k"]), 1))
    assert "shop:scale" in repr(expr)
    plan = compile(expr, backend="json")
    saved = plan.dumps(fmt)
    assert "def scale" not in saved
    loaded = Plan.loads(saved, fmt, backend="json")
    assert loaded.ir == plan.ir
    op.unregister("shop:scale")
    assert loaded.extract({"rows": [{"x": 3}], "k": 4}) == [11]
    with pytest.raises(Exception, match="unregistered extension shop:scale"):
        Plan.loads(saved, fmt, backend="json")


def test_udf_errors_and_nested_output():
    @udf("shop:pack")
    def pack(n):
        if n == 0:
            raise ValueError("invalid count")
        if n == -1:
            return float("inf")
        return {"nested": [n, None, True, 0.5, "text"]}

    try:
        plan = compile(T["rows"].map(pack(T), on_error="null"), backend="json")
        assert plan.extract({"rows": [0, 2, -1]}) == [None, pack(2), None]
        with pytest.raises(Exception, match="invalid count"):
            compile(pack(T), backend="json").extract(0)
    finally:
        op.unregister("shop:pack")


def test_subplan_extension_and_unsafe_source(scale):
    plan = compile(T["html"].parse_html(scale(T.css("i").text().int(), 2)), backend="json")
    assert plan.extract({"html": "<i>5</i>"}) == 10
    with pytest.raises(ValueError):
        Plan.loads("from oxide_parse import load_plugin\nschema = load_plugin('demo')", "python")
    with pytest.raises(ValueError):
        T.call("not.a.module:foo")
    with pytest.raises((TypeError, ValueError)):
        op.register_plugin(object())


def test_native_wheel_and_fallback():
    pytest.importorskip("oxide_demo")

    @udf("demo:scale")
    def fallback(x, y):
        return x * y

    try:
        source = T["a"].call("demo:scale", 2)
        old = compile(source, backend="json")
        assert op.load_plugin("demo") == ("demo:echo", "demo:scale")
        native = Plan.loads(old.dumps("json"), "json", backend="json")
        echo = compile(T.call("demo:echo"), backend="json")
        absent = compile({"result": T.css("i").text().int().call("demo:scale", 2).default(0)}, backend="stream")
        assert absent.extract("<p>nothing</p>") == {"result": 0}
        op.unregister("demo:scale", native_only=True)
        op.unregister("demo:echo")
        restored = compile(source, backend="json")
        assert old.ir == native.ir == restored.ir
        for plan in [old, native, restored]:
            assert plan.extract({"a": 6}) == 12
        # Native code rejects strings, the Python fallback repeats them.
        with pytest.raises(Exception, match="scale expects two integers"):
            native.extract({"a": "hello"})
        assert restored.extract({"a": "hello"}) == "hellohello"
        assert native.extract_batch(['{"a":6}'] * 200, threads=4) == [12] * 200
        data = {"list": [1, 2.5, None, True, {"key": "café"}]}
        assert echo.extract(data) == data
    finally:
        op.unregister("demo:scale")
        op.unregister("demo:echo")


def test_portable_function_can_share_call_name(scale):
    @fn
    def call(n):
        return n + 1

    plan = compile(call(scale(T, 2)), backend="json")
    restored = Plan.loads(plan.to_python(), "python", backend="json")
    assert restored.extract(3) == 7


def test_registration_is_explicit():
    expr = T.call("missing:method")
    assert "unregistered extension" in str(op.validate_ir(op.to_ir(expr), backend="json"))
    with pytest.raises(TypeError, match="synchronous"):
        @udf("bad:async")
        async def not_sync(n):
            return n
