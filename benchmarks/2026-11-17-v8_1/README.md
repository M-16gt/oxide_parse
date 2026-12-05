# v8.1 — Update Verification

Updated from `oxide_parse_v8_1.zip`, release/full, Windows x86_64, Python 3.13.7.

## Checks

- Rust — 87 passed, 0 failed.
- Python — 1192 passed, 196 skipped, 13 xfailed.
- Conformance — 0 FAIL, 0 ERROR in the tested subset. Summary in the sibling folder `2026-11-17-v8_1-conformance`.
- Benchmarks `01_catalog`, `05_hybrid_json`, `09_bottlenecks` completed without errors, 7 repeats each.

While checking the archive, a failure in `stage2::js_json_extracts_state_from_script` was found.
The optimizer was removing `text` before `js_json`, and `stream::text_like_op` did not allow `JsJson`.
The operation was added to the list. After rebuilding, all tests passed.

## Comparison with v8.0

| Scenario | lite v8 → v8.1, ms | stream v8 → v8.1, ms |
|---|---:|---:|
| 10000 items, without noise | 66.074 → 62.236 | 53.724 → 54.492 |
| 10000 items, with noise | 121.737 → 115.380 | 94.208 → 97.711 |
| Hybrid HTML/JSON | 4.337 → 4.830 | 6.048 → 5.907 |

On catalogs, lite time decreased by 4–13%; these measurements did not confirm the claimed 15–25% speedup.
In selector fanout lite with 11 selectors, time increased from 11.644 to 15.259 ms.
These are separate runs on a PC; temperature and background load were not measured.
Input pages and benchmark scripts match v8.0.

## Repository Contents

Intermediate conformance runs from November 15, quick v7.2, and full v7.3 prior to the final
bugfix were removed from the Git index. Their local copies are preserved and added to `.gitignore`.
Detailed `native_*.json`, `python_*.json`, logs, builds, archives, and caches remain local.
Git stores benchmark sources, final summaries, and representative version comparisons.
