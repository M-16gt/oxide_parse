# Conformance Testing for `lite` and `stream`

Conformance suite added during v7.3. Engine sources are tested against upstream expectations without altering test fixtures. Divergences remain explicit test failures and appear in the conformance report; a non-zero exit code when mismatches occur is expected.

## Running the Suite

```powershell
uv sync --extra test --extra bench

# One-time download of pinned upstream fixtures
uv run python scripts/fetch_conformance_suites.py

# Offline hash verification and JSON generation
uv run python scripts/fetch_conformance_suites.py --offline

$env:CONFORMANCE_REPORT_DIR = "$PWD/benchmarks/conformance-local"
cargo test -p oxide_parse-core --features full --test conformance -- --nocapture
uv run --extra test pytest tests/test_conformance.py -q --tb=short

# Real WHATWG HTML spec page. First run downloads and caches it
uv run --extra bench python benches/stress_whatwg_slickspeed.py --repeat 3 --output benchmarks/conformance-local/stress.json

# Cache-only run (offline)
uv run --extra bench python benches/stress_whatwg_slickspeed.py --offline --repeat 3 --output benchmarks/conformance-local/stress.json
```

Run `pytest` after the stress script to include stress timings in `REPORT.md`. To reproduce a single case, pass its parametrized ID from the report:

```powershell
uv run --extra test pytest 'tests/test_conformance.py::test_xpath_lxml[libxml2/functions:35-lite]' -vv
```

Without `CONFORMANCE_REPORT_DIR`, Rust and Python write reports under `target/conformance`. Use a dedicated directory per full run; partial pytest runs only update the Python entries for the executed tests.

## Fixture Sources

`tests/fixtures/conformance/external_suites.json` stores converted test cases alongside source URLs, revisions, and SHA-256 digests. Original files and licenses sit in adjacent subdirectories. The loader never executes external Go or TypeScript code, rejects invalid or empty downloads without overwriting existing fixtures, and verifies file hashes offline. Both `pytest` and `cargo` run completely offline.

| Source | Included subset | Cases |
|---|---|---:|
| html5lib-tests | `tree-construction/tests1`, `tests2`, `tables01`, `scriptdata01`, `entities01` | 295 |
| html5lib-tests | `tokenizer/test1`, `entities`, `numericEntities` | 485 |
| andybalholm/cascadia | Full `selectorTests` table from `selector_test.go` | 114 |
| fb55/css-select | Immutable Sizzle document-context tests | 15 |
| GNOME/libxml2 | `XPath/expr/base`, `floats`, `functions`, `strings` | 171 |
| Local cases | XPath paths, axes, unions, and functions with `lxml` oracle | 18 |

The `html5lib-tests` revision is pinned before the WPT `tree-construction` move. Dynamic Sizzle tests that mutate the DOM or require JS context are excluded, as are NWMatcher/Qwery and WPT `domxpath`. `libxml2/test/XPath/docs/simple` and `tests/simplebase` run on `backend="xml"` against `lxml.etree.XML`, alongside static WPT CSS Selectors Level 4, fragment-context (`fragment`), `scripting`, and headless Edge CDP applied-case checks (`tests/test_applied_cases_gaps.py`).

## What Is Verified

- **Rust (`tests/conformance.rs`)**: checks four embedded trees, CSS, XPath, external tokenizer fixtures, and tree construction (including any extra `.dat` files in `html5lib-tests/tree-construction`). `native_selector_capabilities.json` records `Selector::stream_unsupported()` output.
- **Python (`tests/test_conformance.py`)**: checks `lite == stream` across all 295 HTML inputs and 10 complex local documents (counts, text, attributes, lists, plus external CSS selectors), compares `lite` against `scraper`, and verifies `auto` matches `scraper` (`html5lib_auto_oracle`) across all standalone `html5lib` cases by escalating from `stream` to `scraper` whenever `Events::needs_dom_reparent` detects cross-block formatting misnesting or stray table content.
- **Upstream CSS checks**: compare `lite` against upstream expected match counts, plus differential comparison against `scraper` (`lite` vs `scraper` alone does not decide correctness; upstream expectations are recorded in JSON).
- **XPath checks**: compare both DOM engines (`lite` and `scraper`) against `lxml`. Non-zero finite floats allow `1e-14` relative tolerance; negative zero, strings, and types are checked explicitly, and `NaN`/`Infinity` are serialized via explicit `nonfinite` markers instead of invalid JSON.

## Scope & Caveats

`PASS`, `FAIL`, `ERROR`, `UNSUPPORTED`, and `KNOWN_DIFFERENCE` are tracked separately. In `REPORT.md`, the pass-rate column displays strict `PASS / (PASS + FAIL + ERROR)` alongside any `KNOWN_DIFFERENCE` share of `(PASS + FAIL + ERROR + KNOWN_DIFFERENCE)` — there is no aggregate threshold hiding individual failures.

Tree projections transparently strip `html`/`head`/`body` wrapper containers, comments, and doctypes while keeping all other elements, attributes, and text; adjacent arena text nodes are coalesced solely in the html5lib-format test dumper.

The tokenizer does not expose `Comment`/`DOCTYPE` tokens or parse error positions, so those are excluded. Non-ground initial tokenizer states and double-escaped UTF-16 cases require separate adapters and are marked `UNSUPPORTED`.

CSS exclusions are tracked in `UNSUPPORTED_CSS`. `stream` checks consult `Selector::stream_unsupported()`. Unexpected compile or runtime errors are never suppressed (e.g. CSS comments inside an otherwise supported selector remain a test error).

### CSS Selector Support Matrix

| Category | Status | Selectors / Extensions | Notes |
|---|---|---|---|
| Standard CSS3/4 | Supported (`lite`, `scraper`, forward-only in `stream`) | Tag, `*`, `#id`, `.class`, `[attr]`, `[attr=v]`, `[attr~=v]`, `[attr\|=v]`, `[attr^=v]`, `[attr$=v]`, `[attr*=v]` (`i`/`s`), combinators (` `, `>`, `+`, `~`), `:root`, `:scope`, `:empty`, `:first-child`, `:last-child`, `:only-child`, `:first-of-type`, `:last-of-type`, `:only-of-type`, `:nth-child`, `:nth-last-child`, `:nth-of-type`, `:nth-last-of-type`, `:not(...)`, `:is(...)`, `:where(...)`, `:has(...)`, `:any-link`, `:link`, `:checked`, `:disabled`, `:enabled`, `:lang(...)` | `stream` rejects lookahead/sibling selectors (`+`, `~`, `:has`, `:last-*`, `:only-*`, `:nth-last-*`, `:empty`, `:parent`, `:contains*`, `:matches*`) |
| Scraping / jQuery / Cascadia extensions | Supported (`lite`, DOM) | `:contains(...)`, `:containsOwn(...)`, `:haschild(...)`, `:matches(regex)`, `:matchesOwn(regex)`, `[attr!=v]`, `[attr#=(regex)]`, `:input`, `:header`, `:button`, `:text`, `:selected`, `:parent` | `[attr!=v]` and `[attr#=(regex)]` also work in `stream`; `scraper` crate does not implement these non-standard extensions |
| Browser-runtime / dynamic state | Unsupported (compile error) | `:visited`, `:target`, `:hover`, `:active`, `:focus`, `:focus-visible`, `:focus-within`, `::before`, `::after`, `::first-line` | No live browser state, history, or layout box; use `.text()` / `.attr()` instead of Scrapy `::text` / `::attr(...)` |

XPath 1.0 supports all core axes (`child`, `descendant`, `descendant-or-self`, `parent`, `ancestor`, `ancestor-or-self`, `self`, `following`, `following-sibling`, `preceding`, `preceding-sibling`, `attribute`, `namespace`), `id()`, `text()`, and `comment()`. Scientific-notation number literals remain excluded as a libxml2 extension outside XPath 1.0.

`markup/events.rs` implements active formatting element reconstruction (Noah's Ark clause), inline adoption-agency Step 9 closing, and `<select>`/`<select in table>` scoping while preserving the `lite == stream` invariant. `KNOWN_DIFFERENCE` lists explicit test IDs for remaining DOM-reparenting `adoption agency` (`furthest_block`) and `foster parenting` cases on `lite`, secondary `<html>` attribute merging, and implicit empty `<head>` differences. Unreviewed divergences fail until investigated.

## Stress Test (WHATWG HTML Spec)

Runs Adapted SlickSpeed selectors against the real single-page WHATWG HTML specification. Each engine runs in an isolated subprocess with a timeout; non-deterministic output or mismatches fail with a non-zero exit code. Import and schema compilation times are excluded from timing; parsing, extraction, and Python object construction are included (1 warmup + 3 timed repeats).
