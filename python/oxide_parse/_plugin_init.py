"""Create a Python or self-contained Rust plugin without fetching dependencies."""
from __future__ import annotations

import keyword
import re
from pathlib import Path

from .integrations import Integration


def _rust_files(module: str, namespace: str) -> dict[str, str]:
    from . import _core

    manifest, lib, export, license_text = _core._abi_sources()
    files = {
        "abi/Cargo.toml": manifest,
        "abi/src/lib.rs": lib,
        "abi/src/export.rs": export,
        "abi/LICENSE": license_text,
        "Cargo.toml": f'''[package]
name = "{module}"
version = "0.1.0"
edition = "2021"
rust-version = "1.82"
publish = false

[workspace]

[lib]
crate-type = ["cdylib"]

[dependencies]
oxide-parse-abi = {{ path = "abi", features = ["python-capsule"] }}
''',
        "src/lib.rs": f'''fn scale(value: i64, factor: i64) -> Result<i64, String> {{
    value.checked_mul(factor).ok_or_else(|| "integer overflow".into())
}}

oxide_parse_abi::export_plugin!({module}, {{
    "{namespace}:scale" => scale,
}});
''',
        ".gitignore": "/target/\n/dist/\n__pycache__/\n",
        "pyproject.toml": '''[build-system]
requires = []
build-backend = "build_plugin"
backend-path = ["."]
''',
    }
    for source, target in [("_plugin_build.py", "build_plugin.py"),
                           ("_plugin_workflow.yml", ".github/workflows/wheels.yml")]:
        text = Path(__file__).with_name(source).read_text(encoding="utf8")
        files[target] = text.replace("__MODULE__", module).replace("__NAMESPACE__", namespace)
    return files


def init_plugin(target: Path, rust: bool) -> None:
    repo = target.name
    if not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,79}", repo):
        raise ValueError("use letters, digits, underscores and hyphens for the plugin directory")
    namespace = Integration(f"github:example/{repo}@v0.1.0").name
    module = repo.replace("-", "_")
    if keyword.iskeyword(module) or module in {"self", "super", "crate", "oxide_parse"}:
        raise ValueError("choose a different plugin module name")
    if rust:
        files = _rust_files(module, namespace)
        instructions = (
            "Run `python build_plugin.py` with Rust 1.82+ and regular CPython (not free-threaded). The ABI is vendored in `abi/`. "
            "Update Cargo.toml before tagging. Pushing a version tag builds and publishes wheels on GitHub. "
            "On Linux use auditwheel repair before publishing local builds. A rerun replaces same-name assets. "
            "Use a fresh tag for changes and wait for all release assets before locking your schema."
        )
    else:
        files = {"oxide_plugin.py": f'''from oxide_parse import udf


@udf("{namespace}:scale")
def scale(value, factor):
    return value * factor
'''}
        instructions = "Commit oxide_plugin.py at the repository root and push a version tag."
    files["README.md"] = f"""# {repo}

{instructions}

Replace OWNER with the reviewed GitHub owner in schema.py.
Set OXIDE_PARSE_TRUSTED_ORGS on both machines after reviewing the plugin.

```python
from oxide_parse import Integration, T

plugin = Integration("github:OWNER/{repo}@v0.1.0")
schema = plugin.scale(T["price"], 2)
```

Run `oxide-parse plugins lock schema.py -o schema.json` to pin this release.
Use `oxide-parse plugins sync schema.json` before loading it with backend="json".
"""
    target.mkdir(parents=True, exist_ok=False)
    for path, content in files.items():
        dest = target / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf8")
