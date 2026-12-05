# v8.0 Verification (November 16, 2026)

Code updated from `oxide_parse_v8_0.zip`. Installed release/full build for Python 3.13.7,
Windows x86_64, with scraper, lite, stream, and json.

## Checks

- Rust — 78 passed, 0 failed, including 8 v8 and conformance tests.
- Python — 1190 passed, 196 skipped, 13 xfailed.
- Pre-commit and mypy passed.
- Full benchmark — 9 scenarios, 18 sections, 7 repeats, no errors.
- WHATWG — three cross-engine comparisons PASS.

In v8, the `url=` argument of `follow` was removed; `request` is used instead.
The package version in the archive manifests is still `0.1.0`.

## Comparison with the Latest v7.3 Run

Comparison against `../2026-11-15-clean-full/results.json`. SHA-256 hashes of all four benchmark
scripts match. The generator is deterministic; item counts and page sizes match.
These are separate runs on a PC; temperature and background process impact were not measured.
Percentages below indicate time change; a negative value means reduced time.

| Items | Noise | lite v7.3 → v8, ms | Change | stream v7.3 → v8, ms | Change |
|---:|:---:|---:|---:|---:|---:|
| 100 | no | 0.612 → 0.742 | +21.2% | 0.570 → 0.648 | +13.7% |
| 100 | yes | 1.406 → 1.325 | −5.7% | 1.256 → 1.078 | −14.2% |
| 1000 | no | 7.314 → 7.133 | −2.5% | 6.738 → 5.707 | −15.3% |
| 1000 | yes | 12.703 → 10.231 | −19.5% | 10.723 → 8.611 | −19.7% |
| 10000 | no | 75.507 → 66.074 | −12.5% | 60.906 → 53.724 | −11.8% |
| 10000 | yes | 133.101 → 121.737 | −8.5% | 93.516 → 94.208 | +0.7% |

Hybrid HTML/JSON on lite — 5.569 → 4.337 ms, 22.1% time reduction.
Text with entities on lite — 2.743 → 3.015 ms, 9.9% increase.

WHATWG, identical 15.24 MiB page, median of three repeats

| Engine | v7.3, ms | v8, ms | Time change |
|---|---:|---:|---:|
| stream | 135.275 | 151.233 | +11.8% |
| lite | 214.559 | 293.530 | +36.8% |
| scraper | 1006.458 | 1413.030 | +40.4% |
| selectolax | 478.760 | 472.182 | −1.4% |

Full results with medians, min, and IQR are in `BENCHMARK_REPORT.md` and `results.json`.
Conformance and WHATWG are saved in `../2026-11-16-v8-conformance/`.
