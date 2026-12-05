# v8.2.1 — Build, Tests, and Benchmarks

Code updated from `oxide_parse_v8_2_1.zip`. Release/full, Windows x86_64, Python 3.13.7.

## Checks

- Rust — 94 passed, 0 failed.
- Python — 1194 passed, 196 skipped, 13 xfailed.
- Full benchmark — 9 scenarios, 18 sections, 7 repeats, no errors.
- WHATWG 15.24 MiB — three cross-engine comparisons PASS.

Kept the previously verified `JsJson` fix in `stream::text_like_op`, which was missing from the archive.
The new Rust `follow` base inheritance test was updated to match the existing contract
for evaluating `request` from the schema context — link selection was moved inside `request`.
Checks for URL, pending request, and child page result were preserved.

## URL Behavior Change

`meta["base_url"]` sets the page URL. A relative `<base href>` is resolved against it,
then the link is resolved against the resulting base. An absolute `<base href>` determines the base.
An explicit `url(base)` has the highest priority, according to the v8.2.1 archive.

## Comparison with Latest v8.1

Medians of parse + extract + Python object creation, ms

| Items | Noise | lite v8.1 → v8.2.1 | stream v8.1 → v8.2.1 |
|---:|:---:|---:|---:|
| 100 | no | 0.707 → 0.556 | 0.625 → 0.572 |
| 100 | yes | 1.149 → 0.839 | 1.054 → 0.749 |
| 1000 | no | 6.679 → 6.277 | 6.032 → 4.871 |
| 1000 | yes | 9.780 → 8.753 | 8.726 → 7.437 |
| 10000 | no | 62.236 → 50.222 | 54.492 → 42.130 |
| 10000 | yes | 115.380 → 91.444 | 97.711 → 74.462 |

On 10000 items, time decreased by 19–24%. These are separate runs on a PC;
temperature and background load were not controlled. Scripts and input data are the same.
Full medians, min, and IQR are saved in `BENCHMARK_REPORT.md` and `results.json`.

WHATWG, median of three repeats — stream 131.915 ms, lite 212.743 ms,
scraper 749.941 ms, selectolax 408.664 ms. Full result in the sibling folder
`2026-11-17-v8_2_1-conformance/stress.json` along with the conformance summary.
