# A native implementation and a Python fallback

Run from the repository root with an activated Python environment containing
the updated oxide_parse build. This example uses a separate maturin wheel.

```sh
python -m pip install ./examples/native_plugin
python -m pytest tests/test_extensions.py
```

```python
from oxide_parse import T, Plan, compile, load_plugin, udf, unregister

@udf("demo:scale")
def scale(x, factor):
    return x * factor

schema = {"prices": T.css("b").map(scale(T.text().int(), 3))}
saved = compile(schema, backend="stream").dumps("json")
load_plugin("demo")
native = Plan.loads(saved, "json", backend="stream")
unregister("demo:scale", native_only=True)
fallback = Plan.loads(saved, "json", backend="stream")
for plan in [native, fallback]:
    assert plan.extract("<b>5</b>") == {"prices": [15]}
```

The application chooses which installed entry points to import. A trusted
module can also provide a capsule directly via
`register_plugin(module._oxide_plugin)`. Native handlers take precedence over
Python when a plan is compiled. An error during execution is reported once
through the normal extraction error handling. It never triggers a second
execution of a different handler.

## ABI v1 contract

See [the Rust types](../../crates/abi/src/lib.rs) and [the example](src/lib.rs).
Export a PyCapsule named `oxide_parse.plugin.v1` whose address points to
a valid OxidePluginV1 header with version 1. The capsule owner must retain
the immutable function table, names and code for the lifetime of the capsule.
Each entry exports a qualified ASCII name and a thread-safe extern C callback.

- Arguments are borrowed for one synchronous call. The first value is the
  input. The remaining 0 to 31 values are positional arguments.
- UTF-8 strings are length-delimited. Lists and maps use contiguous children.
  Each map child carries its key. Numbers are signed 64-bit or finite doubles.
- Call the supplied receiver exactly once on the same thread with a valid
  output tree or an ERROR string. Output buffers must remain valid until
  the receiver returns. The host copies the output. Never store host pointers.
- Never unwind across the boundary or use Python APIs in the native callback.
  Multiple threads may call it concurrently without the GIL.
- Loading a native plugin grants it the privileges of the host process.
  The ABI is not a sandbox. Only register functions safe for the schemas and
  data you accept. Untrusted schemas can call any registered extension.
