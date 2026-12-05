# oxide_parse v7 vs v6: paired benchmark

PC: Intel N97, 4 cores / 4 threads, 16 GB RAM. Both versions were measured anew on the same PC in a single run.

OS: Windows-11-10.0.26200-SP0. Python: 3.13.7 (tags/v3.13.7:bcee1c3, Aug 14 2025, 14:15:11) [MSC v.1944 64 bit (AMD64)].

## Methodology

100, 1000, and 10000 products, each size with and without noise. HTML and schema are identical for both versions. Noise adds 110 bytes of unused markup per product.

v6 is the saved installed release/full from commit a110cf3; its SHA-256 matches the module from the previous v6 report. v7 is a fresh release/full build with the same settings. Each package is loaded into a separate persistent process of the same Python. Only one process is active during the timer; no compilation ran in parallel.

One warmup per combination. Seven global rounds: in each round, the six scenarios are shuffled, then the implementation groups. For each engine, v6/v7 calls are adjacent in random order; external libraries are measured once per scenario round. There is a 0.25 s pause before each call. This reduces dependence on fixed ordering, but does not eliminate throttling or Windows load.

Measured inside the worker: parse + extract + Python object creation. Plans are compiled in advance. Imports, HTML, build, IPC, gc.collect(), verification, and result deletion are outside the timer. GC is enabled. After each call, all fields of all products are checked against an independently constructed expected object.

Total 420 measurements: 252 for oxide_parse (2 versions × 3 engines × 6 scenarios × 7 repeats) and 168 for external libraries. Warmups are excluded.

## v6 and v7: time medians, ms

At 10000 products there is no noticeable gain for lite and stream by the medians of this run: differences are about 0–2%, changing direction across scenarios. For scraper, the median is lower by about 5% without noise and 10% with noise. At 1000 products, v7 medians are lower for all three engines, but overlapping ranges and only seven repeats do not warrant claiming a consistent speedup of that magnitude.

Important outlier: one v6/scraper call on 10000 products without noise took 4607 ms with a median of 175 ms. The call is retained in the data and not excluded. The cause was not measured; it cannot be attributed to v6 code. Paired ratios are also shown below, but in places differ from the ratio of medians and win in only 4–5 of 7 pairs.

| Products | Noise | lite v6 | lite v7 | stream v6 | stream v7 | scraper v6 | scraper v7 |
|---:|:---:|---:|---:|---:|---:|---:|---:|
| 100 | False | 0.731 | 0.695 | 0.447 | 0.475 | 1.777 | 1.845 |
| 100 | True | 0.929 | 0.800 | 0.735 | 0.720 | 3.089 | 2.660 |
| 1000 | False | 7.292 | 6.413 | 5.282 | 4.588 | 17.925 | 14.785 |
| 1000 | True | 9.412 | 7.529 | 6.353 | 6.213 | 28.215 | 23.703 |
| 10000 | False | 65.200 | 63.675 | 47.750 | 48.210 | 174.923 | 165.903 |
| 10000 | True | 75.553 | 76.227 | 53.752 | 53.435 | 277.265 | 248.744 |

## Paired speedup: v6/v7

Median of seven ratios of adjacent v6/v7 measurements. Greater than 1 means v7 is faster. In parentheses is the number of pairs out of 7 where v7 is faster. This differs from the ratio of two separate medians.

| Products | Noise | lite | stream | scraper |
|---:|:---:|---:|---:|---:|
| 100 | False | 1.056x (6/7) | 1.036x (4/7) | 0.951x (2/7) |
| 100 | True | 1.161x (5/7) | 1.020x (5/7) | 1.191x (6/7) |
| 1000 | False | 1.121x (6/7) | 1.084x (5/7) | 1.139x (5/7) |
| 1000 | True | 1.255x (4/7) | 1.112x (5/7) | 1.152x (5/7) |
| 10000 | False | 1.032x (5/7) | 1.063x (4/7) | 1.171x (4/7) |
| 10000 | True | 1.056x (4/7) | 1.014x (4/7) | 1.242x (5/7) |

## External libraries: medians, ms

| Products | Noise | selectolax | parsel | bs4+lxml | bs4+html.parser |
|---:|:---:|---:|---:|---:|---:|
| 100 | False | 3.156 | 14.988 | 38.101 | 39.861 |
| 100 | True | 4.404 | 18.065 | 69.736 | 78.948 |
| 1000 | False | 30.332 | 159.018 | 372.177 | 440.705 |
| 1000 | True | 39.854 | 144.800 | 627.022 | 749.835 |
| 10000 | False | 322.120 | 1486.991 | 3703.535 | 3896.323 |
| 10000 | True | 361.062 | 2006.847 | 6231.343 | 7504.303 |

## Spread, ms

| Products | Noise | Version / implementation | Min | Median | Max |
|---:|:---:|---|---:|---:|---:|
| 100 | False | v6: oxide_parse [lite] | 0.613 | 0.731 | 0.784 |
| 100 | False | v6: oxide_parse [stream] | 0.413 | 0.447 | 1.074 |
| 100 | False | v6: oxide_parse [scraper] | 1.216 | 1.777 | 1.964 |
| 100 | False | v7: oxide_parse [lite] | 0.531 | 0.695 | 0.977 |
| 100 | False | v7: oxide_parse [stream] | 0.388 | 0.475 | 0.541 |
| 100 | False | v7: oxide_parse [scraper] | 1.204 | 1.845 | 2.356 |
| 100 | False | v7: selectolax | 2.445 | 3.156 | 5.111 |
| 100 | False | v7: parsel | 13.258 | 14.988 | 16.706 |
| 100 | False | v7: bs4 + lxml | 32.127 | 38.101 | 53.067 |
| 100 | False | v7: bs4 + html.parser | 34.982 | 39.861 | 60.008 |
| 100 | True | v6: oxide_parse [lite] | 0.840 | 0.929 | 1.287 |
| 100 | True | v6: oxide_parse [stream] | 0.513 | 0.735 | 1.006 |
| 100 | True | v6: oxide_parse [scraper] | 2.538 | 3.089 | 6.207 |
| 100 | True | v7: oxide_parse [lite] | 0.657 | 0.800 | 1.227 |
| 100 | True | v7: oxide_parse [stream] | 0.538 | 0.720 | 0.762 |
| 100 | True | v7: oxide_parse [scraper] | 1.981 | 2.660 | 3.557 |
| 100 | True | v7: selectolax | 4.103 | 4.404 | 5.654 |
| 100 | True | v7: parsel | 13.684 | 18.065 | 22.025 |
| 100 | True | v7: bs4 + lxml | 50.497 | 69.736 | 118.046 |
| 100 | True | v7: bs4 + html.parser | 57.065 | 78.948 | 113.866 |
| 1000 | False | v6: oxide_parse [lite] | 6.889 | 7.292 | 9.285 |
| 1000 | False | v6: oxide_parse [stream] | 3.683 | 5.282 | 6.916 |
| 1000 | False | v6: oxide_parse [scraper] | 14.099 | 17.925 | 20.309 |
| 1000 | False | v7: oxide_parse [lite] | 5.491 | 6.413 | 8.959 |
| 1000 | False | v7: oxide_parse [stream] | 3.384 | 4.588 | 6.144 |
| 1000 | False | v7: oxide_parse [scraper] | 12.367 | 14.785 | 19.237 |
| 1000 | False | v7: selectolax | 26.203 | 30.332 | 43.735 |
| 1000 | False | v7: parsel | 125.362 | 159.018 | 301.797 |
| 1000 | False | v7: bs4 + lxml | 339.543 | 372.177 | 1241.301 |
| 1000 | False | v7: bs4 + html.parser | 380.763 | 440.705 | 2183.814 |
| 1000 | True | v6: oxide_parse [lite] | 6.445 | 9.412 | 13.037 |
| 1000 | True | v6: oxide_parse [stream] | 5.423 | 6.353 | 9.179 |
| 1000 | True | v6: oxide_parse [scraper] | 20.988 | 28.215 | 35.164 |
| 1000 | True | v7: oxide_parse [lite] | 6.591 | 7.529 | 14.840 |
| 1000 | True | v7: oxide_parse [stream] | 4.909 | 6.213 | 8.401 |
| 1000 | True | v7: oxide_parse [scraper] | 19.912 | 23.703 | 73.904 |
| 1000 | True | v7: selectolax | 29.856 | 39.854 | 48.845 |
| 1000 | True | v7: parsel | 134.327 | 144.800 | 293.245 |
| 1000 | True | v7: bs4 + lxml | 536.886 | 627.022 | 1300.292 |
| 1000 | True | v7: bs4 + html.parser | 590.095 | 749.835 | 3824.594 |
| 10000 | False | v6: oxide_parse [lite] | 57.443 | 65.200 | 83.983 |
| 10000 | False | v6: oxide_parse [stream] | 41.268 | 47.750 | 76.582 |
| 10000 | False | v6: oxide_parse [scraper] | 143.664 | 174.923 | 4607.241 |
| 10000 | False | v7: oxide_parse [lite] | 53.631 | 63.675 | 81.111 |
| 10000 | False | v7: oxide_parse [stream] | 40.362 | 48.210 | 60.408 |
| 10000 | False | v7: oxide_parse [scraper] | 129.630 | 165.903 | 244.576 |
| 10000 | False | v7: selectolax | 266.743 | 322.120 | 532.135 |
| 10000 | False | v7: parsel | 1315.755 | 1486.991 | 1917.725 |
| 10000 | False | v7: bs4 + lxml | 3455.852 | 3703.535 | 4192.511 |
| 10000 | False | v7: bs4 + html.parser | 3647.581 | 3896.323 | 5714.493 |
| 10000 | True | v6: oxide_parse [lite] | 70.183 | 75.553 | 104.715 |
| 10000 | True | v6: oxide_parse [stream] | 50.086 | 53.752 | 117.815 |
| 10000 | True | v6: oxide_parse [scraper] | 232.880 | 277.265 | 830.372 |
| 10000 | True | v7: oxide_parse [lite] | 64.925 | 76.227 | 96.202 |
| 10000 | True | v7: oxide_parse [stream] | 47.666 | 53.435 | 87.437 |
| 10000 | True | v7: oxide_parse [scraper] | 209.486 | 248.744 | 307.043 |
| 10000 | True | v7: selectolax | 329.449 | 361.062 | 658.972 |
| 10000 | True | v7: parsel | 1499.584 | 2006.847 | 2597.467 |
| 10000 | True | v7: bs4 + lxml | 5972.247 | 6231.343 | 7144.097 |
| 10000 | True | v7: bs4 + html.parser | 6467.687 | 7504.303 | 8020.207 |

## Limitations

This is a single run of a synthetic schema on a workstation PC. Temperature, frequencies, scheduler, and background processes were not pinned. With small differences and 7 repeats, one cannot conclude a statistically proven speedup. Numbers from the old v6 report are not used directly to assess gains: baseline v6 was re-measured alongside v7.

The test extracts a list of cards. Early-exit speedup of stream for single-field-only schemas and adaptive asymptotics are not measured separately by this test. JSON and XPath are also outside this HTML/CSS schema.

## Checks and reproduction

39 Rust tests, 21 Python tests, mypy, seven examples. A missing Store trait import in a Rust test was fixed in the archive; release/full settings and identical benchmark result shape were preserved.

```powershell
uv run python -u benches/bench_compare.py --baseline PATH_TO_V6 --candidate PATH_TO_V7 --sizes 100 1000 10000 --repeat 7 --cooldown 0.25 --output benchmarks/new-comparison/results.json
```

PATH_TO_V6 and PATH_TO_V7 are directories with a standalone oxide_parse folder containing Python files and the corresponding release .pyd. Reproduction requires saved packages for both versions; they are not committed to Git. results.json contains package/native module/source hashes, dependency versions, all results, and the actual call order. run.log contains progress.

External library versions: beautifulsoup4 4.15.0, lxml 6.1.3, parsel 1.12.1, selectolax 1.0.2.
