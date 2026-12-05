# Final v7.3 bugfix verification

Fixes were applied according to `Final_Bugfix_Conformance_Suite_v7_3_Clean.md`.
Build: release, features full, Windows x86_64, Python 3.13.

## Checks

- Rust: 69 tests passed, no failures.
- Python: 1189 passed, 196 skipped, 13 xfailed; no failures or errors.
- XPath/lxml: 318 PASS, 60 UNSUPPORTED; previously 34 FAIL.
- Native tree: 256 PASS, 39 KNOWN_DIFFERENCE; previously 237 PASS, 41 FAIL, 17 KNOWN_DIFFERENCE.
  Of the 41 previous failures, 19 are fixed and 22 are classified according to the guide.
- Tokenizer: 472 PASS, 13 UNSUPPORTED.
- Pre-commit and mypy passed.
- Full benchmark: all nine scenarios completed without errors.
- WHATWG, 15.24 MiB, median of three repeats: stream 135.275 ms,
  lite 214.559 ms, selectolax 478.760 ms, scraper 1006.458 ms.
  All three cross-engine result comparisons — PASS; data in `stress.json`.

`0 FAIL / 0 ERROR` applies to the tested subset. Full HTML5 compatibility
is not claimed: foster parenting, adoption agency, and other listed limitations
are kept in the reports separately from passing comparisons.

## Clarification to the guide

Under literal application, `tests1:51` remained. In `project_outline`, the condition
`!prev_rest[1..].starts_with(' ')` prevented merging adjacent text nodes
starting with a space. The condition was removed in accordance with the merging rule
described in the guide. Reference data and engine code for this case were not altered.

## Artifacts

- `REPORT.md`: conformance summary.
- `native_*.json`, `python_*.json`: full inputs and comparison results.
- `../2026-11-15-clean-full/`: full benchmark of nine scenarios, seven repeats,
  100/1000/10000 products with and without noise; result checks outside the timer.

Benchmarks run separately from build and tests. Comparison with past dates
is not a paired measurement: background processes and thermal conditions are not controlled.
