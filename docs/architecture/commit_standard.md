# Commit Message Standard

English | [Russian](../ru/architecture/commit_standard.md)

Every commit in `oxide_parse` must document **what** changed, **how** it was implemented, **where** each layer was touched, and **how** it was verified. Follow this specification for all changes on `main` and pull requests.

## Language, Encoding, and Atomicity

- Encode commit messages in UTF-8 using plain English imperative prose.
- Keep one logical change per commit: do not mix unrelated cleanups or formatting edits with functional fixes.
- Whenever a change alters IR operations, Python signatures, or behavior documented for users, include the synchronized IR schema (`python/oxide_parse/ir.schema.json`), type stubs (`python/oxide_parse/_core.pyi`), LLM bundles (`llms.txt`, `llms-full.txt`), and EN/RU documentation in the same commit.

## Commit Layout (Where Each Detail Goes)

Every non-trivial commit uses this three-block structure separated by blank lines:

```text
<type>(<scope>): <imperative summary up to 72 chars>

Why:
<1-3 sentences stating the root cause, broken invariant, or user need>

Changes:
- <layer/path>: <exact behavioral, API, IR, or engine change>
- <layer/path>: <exact behavioral, API, IR, or engine change>

Verification:
- <exact test/check commands executed and pass counts>
- <benchmark suite, baseline SHA, OS/runner, median & 95% CI when touching hot paths>

Refs: #<issue-or-audit-id>
Breaking-Change: <before -> after migration note when compatibility changes>
```

## Header Rules: Type, Scope, and Subject

Format: `<type>(<scope>): <summary>` (or `Release oxide-parse <version>` for version bump/release commits).

### Allowed `<type>` Values

| Type | When to use |
|---|---|
| `feat` | New DSL operation, IR node, CLI option, Python API, or engine capability |
| `fix` | Bug fix restoring HTML5/CSS/XPath parity, error paths, safety, or invariants |
| `perf` | Optimization improving throughput, latency, allocations, or memory use |
| `refactor` | Internal restructuring without changing external behavior or IR semantics |
| `docs` | Documentation, guides, changelogs, prompts, or EN/RU mirror updates |
| `test` | Unit, integration, property, fuzz, or conformance tests without production code changes |
| `bench` | Benchmark harnesses, corpus updates, or saved measurement reports |
| `build` | Cargo manifests, dependencies, maturin settings, lockfiles, or packaging |
| `ci` | GitHub Actions workflows, regression gates, or release automation |
| `chore` | Maintenance tasks (gitignore, pre-commit config, tooling scripts) |
| `release` | Synchronized version bumps and release metadata updates |

### Allowed `<scope>` Values

Use the scope corresponding to the primary repository layer (or a slash-joined pair such as `lite/stream` or `ir/dsl` when a single logical change spans two coupled layers):

| Scope | Repository Layer |
|---|---|
| `core` | Cross-cutting Rust core changes in `crates/core/src/` |
| `tokenizer` | HTML/XML tokenizer and entity decoder (`markup/tokenizer.rs`, `markup/entities.rs`) |
| `events` | Tree-builder state machine and event stream (`markup/events.rs`, `markup/arena.rs`) |
| `css` | CSS selector parser, compiler, and matchers (`markup/css.rs`) |
| `xpath` | XPath 1.0 parser and evaluator (`crates/core/src/xpath/`) |
| `lite` | Arena DOM engine (`engines/lite.rs`) |
| `stream` | Single-pass streaming engine (`engines/stream.rs`) |
| `scraper` | `html5ever` / `scraper` DOM engine (`engines/scraper.rs`) |
| `xml` | XML arena DOM engine (`engines/xml.rs`) |
| `json` | JSON data engine (`engines/json.rs`) |
| `adaptive` | Fingerprinting, similarity scoring, list relocation, store persistence (`adaptive.rs`) |
| `exec` | Generic executor, `Session` state machine, repair rollback (`exec.rs`) |
| `ir` | `Expr` / `Op` AST, JSON/YAML codecs, `plan.rs` optimizer, `ir_spec.py` |
| `py` | PyO3 native extension bindings and `_core.pyi` stubs (`crates/py/src/`) |
| `dsl` | Python `T` DSL, `Plan`, `migrate`, `formats`, `crawl` (`python/oxide_parse/`) |
| `cli` | `oxide-parse` CLI commands and flags (`python/oxide_parse/__main__.py`) |
| `migrate` | Crawl4AI / selector-map / prompt migration helpers (`migrate.py`) |
| `prompts` | Built-in LLM prompts (`prompts.py`, `docs/ai/`) |
| `fuzz` | `cargo-fuzz` targets and `proptest` suites (`fuzz/`, `tests/proptest_engines.rs`) |
| `conformance` | `html5lib`, `cascadia`, `Sizzle`, `libxml2` conformance suites and runners |
| `bench` | Criterion / `suite_v7` harnesses and report generators |
| `docs` | English and Russian Markdown docs, `llms.txt`, `llms-full.txt` |
| `ci` | Workflows in `.github/workflows/` |
| `release` | Package versions, PyPI workflow, `CHANGELOG` |

### Subject Line Rules

1. Maximum length: **72 characters** for the entire header line.
2. Start the `<summary>` with a lowercase English verb in imperative present tense (`add`, `fix`, `preserve`, `reject`, `optimize`, never `added`, `fixes`, `updating`).
3. Do not end the subject with a period (`.`).
4. State the concrete behavior changed; reject vague subjects like `fix bug`, `update docs`, `wip`, or `misc changes`.

## Body Rules: What and How to Describe

Wrap body lines at 100 characters (except verbatim commands, URLs, paths, or tabular data). Leave one blank line after the subject and between `Why:`, `Changes:`, `Verification:`, and footers.

### 1. `Why:`

State in 1–3 sentences *why* the change exists:
- Name the bug symptom, spec rule (HTML5, CSS Selectors, XPath 1.0), parity violation (`lite` vs `stream` vs `scraper`), audit item, or user requirement.
- May be omitted only for self-explanatory one-file `docs` or `chore` typo fixes.

### 2. `Changes:`

Write one `- <where>: <what changed>` bullet per modified subsystem or file group:
- **IR & DSL (`ir.rs`, `ir_spec.py`, `expr.py`, `decompile.py`, `ir.schema.json`)**: list added/updated `Op` variants, arguments, defaults, and schema regeneration.
- **Engines & Parity (`stream`, `lite`, `scraper`, `xml`, `json`, `auto`)**: state which engines are affected, whether streaming eligibility changes, and when `auto` escalates or falls back.
- **Public Python API, Stubs & CLI (`crates/py`, `_core.pyi`, `plan.py`, `__main__.py`)**: name new parameters, defaults, warnings, exceptions, or CLI flags.
- **Docs & Generated Artifacts (`docs/`, `docs/ru/`, `benchmarks/`, `llms.txt`)**: confirm EN and RU mirrors, links, and executable doc examples were updated together.

### 3. `Verification:`

List exact checks executed **after the final edit** and report observed pass counts:
- Rust unit, integration, and feature-isolated checks (`cargo test -p oxide_parse-core --locked --features full`, `cargo check --no-default-features --features ...`).
- Python type checks, schema drift checks, and pytest (`mypy python/oxide_parse`, `python scripts/gen_ir_schema.py --check`, `python scripts/build_llms_txt.py --check`, `pytest -q`).
- **Hot-path performance changes** (any edit to `tokenizer`, `events`, `css`, `lite`, `stream`, `exec`, or `crates/py` batch loops): record the benchmark harness (`engines` Criterion or `suite_v7`), reference baseline commit SHA, OS/runner, median timings, and 95% confidence interval against the `+15%` CI gate.

## Footer Rules

Place trailers after a blank line at the bottom in `Key: value` form:
- `Refs: #123` / `Closes: #123` — linked GitHub issue, PR, or audit item number.
- `Co-authored-by: Name <email>` — when pairing or crediting another author.
- `Breaking-Change: <description>` — **mandatory** whenever public Python APIs, CLI flags/exit codes, adaptive store compatibility, or serialized IR formats break backwards compatibility (explain the migration path).

## Complete Examples (Good vs Bad)

### Good: Feature Spanning IR, Rust Core, Python DSL, and Docs

```text
feat(ir/dsl): add T.comments() and T.doctype() across engines

Why:
HTML pages often embed structured markers or build metadata in comments and
document type declarations that the tokenizer previously discarded.

Changes:
- crates/core/src/markup/: collect comment spans and doctype lazily in
  tokenizer/arena without adding work to the default stream hot path.
- crates/core/src/engines/: implement Dom::comments, Dom::doc_comments, and
  Dom::doctype on lite, scraper, xml, and specialized stream pipelines.
- crates/core/src/ir.rs & python/oxide_parse/: add Op::Comments and
  Op::Doctype, T.comments(deep=...), T.doctype(), decompile(), and schema.
- docs/ & docs/ru/: document new primitives and verify parity examples.

Verification:
- cargo test -p oxide_parse-core --locked --features full (123 passed)
- python -m pytest -m "not live_llm" -q (1733 passed, 86 skipped, 12 xfailed)
- cargo bench -p oxide_parse-core --features full --bench engines -- --quick

Refs: #8
```

### Good: Bug Fix

```text
fix(tokenizer): stop abrupt comments from swallowing trailing markup

Why:
Abrupt comments (`<!-->` and `<!--->`) skipped forward to the next `-->` and
consumed valid elements later in the document on lite and stream.

Changes:
- crates/core/src/markup/tokenizer.rs: handle short-closed comments inside
  skip_comment without scanning past the closing `>`.
- crates/core/tests/engines.rs: add regression test for `<!-->` and `<!--->`.

Verification:
- cargo test -p oxide_parse-core --locked --features full (123 passed)
```

### Good: Performance Optimization

```text
perf(lite/stream): skip unused attribute scans in hot path

Why:
Running all compiled selectors on every open tag wasted CPU on documents where
selectors only inspect tag names or already-finished single captures.

Changes:
- crates/core/src/engines/stream.rs: gate attribute extraction behind
  per-selector epoch memoization and need flags.

Verification:
- Baseline: ad49ab9 (ubuntu-22.04 and macos-15 Criterion runners)
- cargo bench -p oxide_parse-core --features full --bench engines: within +15% gate
- cargo test -p oxide_parse-core --locked --features full (123 passed)
```

### Bad vs Corrected

```text
# BAD: vague subject, no layers, no why, no verification
fix bug in parser

# GOOD: explicit type/scope, cause, exact files/behavior, observed test run
fix(events): preserve implicit body boundary for stray end tags
```

## Pre-Commit Verification Checklist

Before running `git commit`, verify:
1. No non-test `.unwrap()`, `.expect(`, `panic!(`, or `unreachable!(` exists in `crates/core/src/` or `crates/py/src/`.
2. Versions match across `pyproject.toml`, `crates/core/Cargo.toml`, `crates/py/Cargo.toml`, `Cargo.lock`, `python/oxide_parse/__init__.py`, and `docs/architecture/publishing.md` (+ `docs/ru/architecture/publishing.md`).
3. `python scripts/gen_ir_schema.py --check` and `python scripts/build_llms_txt.py --check` pass.
4. `mypy python/oxide_parse`, `pytest -q`, and `cargo test -p oxide_parse-core --locked --features full` pass.
5. Every changed English doc has an up-to-date 1:1 Russian mirror under `docs/ru/` (or `*.ru.md`) and benchmark reports exist in both `<NAME>.md` and `<NAME>.ru.md`.
