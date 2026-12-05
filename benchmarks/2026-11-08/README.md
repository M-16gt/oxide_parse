# Local benchmark oxide_parse v3 — November 8, 2026

PC: Intel N97, 4 cores / 4 threads, 16 GB RAM (15.75 GiB per Windows).
OS: Windows-11-10.0.26200-SP0. Python: 3.13.7 (tags/v3.13.7:bcee1c3, Aug 14 2025, 14:15:11) [MSC v.1944 64 bit (AMD64)].

Measured 100, 1000, and 10000 products, each size with and without noise. Noise adds 110 bytes of unused markup after each product. All implementations extract the same object with the page title and full product list. Result equality is verified during warmup and after every measurement.

One warmup and seven measurements per implementation in each scenario. Implementation order is shuffled before each round with seed=20261108. Scenarios run sequentially. GC is enabled; gc.collect() is called before each measurement outside the timer. Result validation and freeing of the returned object are performed after stopping the timer.

Time includes HTML parsing, extraction, and creating the Python result for a single document. oxide_parse plans are compiled in advance. HTML generation, imports, plan compilation, and result validation are excluded from the measurements. This measures the Python API. Pure Rust and extract_many require separate benchmarks.

Build is configured as release + full. SHA-256 of the loaded extension: `0f28a65e59bb32d7364fe6c44cd8d029a6ce49c9359a7b307898a14277cd0f8d`. Measured working v3 code prior to commit; base commit: `5d9a92dde51cccfaee04c61710834c9beaa97edf`. Source hashes and all individual measurements are saved in results.json.

This is a single full run on a workstation PC under Windows. OS load, CPU temperature, and scheduler are not isolated. Min/max values are provided to assess variance. Results apply to this synthetic schema and may differ on other pages.

## Medians, milliseconds

| Products | Noise | KiB | lite | stream | scraper | selectolax | parsel | bs4+lxml | bs4+html.parser |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | False | 19.347 | 0.869 | 1.034 | 1.705 | 3.526 | 19.362 | 48.289 | 49.937 |
| 100 | True | 30.089 | 1.031 | 1.179 | 2.630 | 3.561 | 17.268 | 63.294 | 76.200 |
| 1000 | False | 197.657 | 9.283 | 9.339 | 19.797 | 35.562 | 148.875 | 473.295 | 476.468 |
| 1000 | True | 305.079 | 9.583 | 11.737 | 27.205 | 37.985 | 205.540 | 707.717 | 751.714 |
| 10000 | False | 2015.060 | 77.538 | 99.859 | 165.544 | 306.469 | 1571.644 | 4516.904 | 4099.307 |
| 10000 | True | 3089.278 | 95.314 | 131.816 | 285.521 | 426.946 | 1737.484 | 6841.871 | 7892.941 |

lite was the fastest across all six scenarios. At 1000 products without noise, stream nearly matches lite. At 10000 products, stream is slower than lite by approximately 1.29x without noise and 1.38x with noise. In these scenarios, no advantage of stream over lite materialized. Comparison with v2 requires running v2 using the same methodology.

## Measurement ranges, milliseconds

| Products | Noise | Implementation | Min | Median | Max |
|---:|:---:|---|---:|---:|---:|
| 100 | False | oxide_parse [lite] | 0.664 | 0.869 | 1.446 |
| 100 | False | oxide_parse [stream] | 0.889 | 1.034 | 1.553 |
| 100 | False | oxide_parse [scraper] | 1.323 | 1.705 | 6.552 |
| 100 | False | selectolax | 3.141 | 3.526 | 5.649 |
| 100 | False | parsel | 14.101 | 19.362 | 23.527 |
| 100 | False | bs4 + lxml | 40.756 | 48.289 | 55.877 |
| 100 | False | bs4 + html.parser | 40.084 | 49.937 | 66.270 |
| 100 | True | oxide_parse [lite] | 0.811 | 1.031 | 2.167 |
| 100 | True | oxide_parse [stream] | 0.915 | 1.179 | 1.430 |
| 100 | True | oxide_parse [scraper] | 1.954 | 2.630 | 3.061 |
| 100 | True | selectolax | 2.855 | 3.561 | 4.219 |
| 100 | True | parsel | 12.743 | 17.268 | 34.738 |
| 100 | True | bs4 + lxml | 54.125 | 63.294 | 77.404 |
| 100 | True | bs4 + html.parser | 56.144 | 76.200 | 91.703 |
| 1000 | False | oxide_parse [lite] | 6.525 | 9.283 | 17.866 |
| 1000 | False | oxide_parse [stream] | 8.359 | 9.339 | 16.342 |
| 1000 | False | oxide_parse [scraper] | 17.802 | 19.797 | 36.041 |
| 1000 | False | selectolax | 26.166 | 35.562 | 888.305 |
| 1000 | False | parsel | 134.943 | 148.875 | 469.523 |
| 1000 | False | bs4 + lxml | 340.758 | 473.295 | 707.367 |
| 1000 | False | bs4 + html.parser | 368.356 | 476.468 | 2318.995 |
| 1000 | True | oxide_parse [lite] | 6.941 | 9.583 | 13.147 |
| 1000 | True | oxide_parse [stream] | 9.969 | 11.737 | 30.048 |
| 1000 | True | oxide_parse [scraper] | 23.902 | 27.205 | 41.604 |
| 1000 | True | selectolax | 31.795 | 37.985 | 48.722 |
| 1000 | True | parsel | 147.007 | 205.540 | 2698.671 |
| 1000 | True | bs4 + lxml | 486.296 | 707.717 | 870.812 |
| 1000 | True | bs4 + html.parser | 627.731 | 751.714 | 1798.755 |
| 10000 | False | oxide_parse [lite] | 61.926 | 77.538 | 126.490 |
| 10000 | False | oxide_parse [stream] | 83.341 | 99.859 | 109.637 |
| 10000 | False | oxide_parse [scraper] | 139.706 | 165.544 | 316.299 |
| 10000 | False | selectolax | 275.783 | 306.469 | 370.401 |
| 10000 | False | parsel | 1374.892 | 1571.644 | 2324.099 |
| 10000 | False | bs4 + lxml | 3520.243 | 4516.904 | 5734.661 |
| 10000 | False | bs4 + html.parser | 3829.355 | 4099.307 | 4283.375 |
| 10000 | True | oxide_parse [lite] | 82.902 | 95.314 | 170.633 |
| 10000 | True | oxide_parse [stream] | 99.531 | 131.816 | 261.953 |
| 10000 | True | oxide_parse [scraper] | 210.746 | 285.521 | 410.915 |
| 10000 | True | selectolax | 362.736 | 426.946 | 530.962 |
| 10000 | True | parsel | 1583.180 | 1737.484 | 2426.948 |
| 10000 | True | bs4 + lxml | 5996.605 | 6841.871 | 8303.919 |
| 10000 | True | bs4 + html.parser | 6988.889 | 7892.941 | 11387.800 |

## Library versions

- oxide-parse 0.1.0
- beautifulsoup4 4.15.0
- lxml 6.1.3
- parsel 1.12.1
- selectolax 1.0.2

## Reproduction

```powershell
uv sync
uv run python -u benches/bench_suite.py --sizes 100 1000 10000 --repeat 7 --output benchmarks/new-run/results.json
```

results.json contains 294 individual measurements, call orders, versions, run parameters, and code hashes. run.log contains the run output.
