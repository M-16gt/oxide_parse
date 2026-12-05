# Contributing to Oxide Parse

English | [Russian](CONTRIBUTING.ru.md)

Open an issue with a small input and the output you expected. For extraction bugs, include the Python DSL or IR, the backend, and the package version. Use [the security policy](SECURITY.md) for vulnerabilities.

Fork the public repository and open a pull request against `main`. Keep each pull request focused and describe any change to parser behavior or public APIs.

## Commit Message Standard

Every commit follows `<type>(<scope>): <imperative summary>` plus `Why:`, `Changes:`, `Verification:`, and optional trailers (`Refs:`, `Breaking-Change:`). Specify modified repository layers (`crates/core`, `crates/py`, `python/oxide_parse`, `docs` + `docs/ru`, `tests`), exact verification commands with pass counts, and baseline benchmark intervals for hot-path edits. See the full [Commit Message Standard](docs/architecture/commit_standard.md).

## Development Setup and Checks

From the repository root, install the development dependencies and build the Rust extension.

```sh
uv sync --extra yaml --extra toml
uv run maturin develop --release --features full
```

Run the checks relevant to your change.

```sh
cargo test -p oxide_parse-core --locked --features full
uv run pytest -q
uv run python scripts/gen_ir_schema.py --check
uv run python scripts/build_llms_txt.py --check
```

Include a focused regression test for a bug fix. For performance changes, report the benchmark, reference commit, runner, and confidence interval using the [benchmark methodology](docs/architecture/benchmarks.md).
