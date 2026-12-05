# Local benchmark oxide_parse v6 — November 10, 2026

PC: Intel N97, 4 cores / 4 threads, 16 GB RAM (15.75 GiB per Windows).
OS: Windows-11-10.0.26200-SP0. Python: 3.13.7 (tags/v3.13.7:bcee1c3, Aug 14 2025, 14:15:11) [MSC v.1944 64 bit (AMD64)].

Measured 100, 1000, and 10000 products, each size with and without noise. Noise adds 110 bytes of unused markup after each product. All implementations extract the same object with the page title and full product list. Result equality is verified during warmup and after every measurement.

One warmup and seven measurements per implementation in each scenario. Implementation order is shuffled before each round with seed=20261108. Scenarios run sequentially. GC is enabled; gc.collect() is called before each measurement outside the timer. Result validation and freeing of the returned object are performed after stopping the timer.

Time includes HTML parsing, extraction, and creating the Python result for a single document. oxide_parse plans are compiled in advance. HTML generation, imports, plan compilation, and result validation are excluded from the measurements. This measures the Python API. Pure Rust and extract_many require separate benchmarks.

Build is configured as release + full. SHA-256 of the loaded extension: `ce843d351d0d32a400b2447ffad7a008ded06a621b4a445bfc6d9ac9148bb794`. Measured working v6 code prior to commit; base commit: `69c565b57dfdd3bb7f4ba824b89564b44b8b9987`. Source hashes and all individual measurements are saved in results.json.

This is a single full run on a workstation PC under Windows. OS load, CPU temperature, and scheduler are not isolated. Min/max values are provided to assess variance. Results apply to this synthetic schema and may differ on other pages.

## Medians, milliseconds

Stream was the fastest across all six scenarios. At 10000 products it is faster than lite by 1.43x without noise and 1.40x with noise.

In this run, 10000 products with noise were processed faster than without noise, including by selectolax, parsel, and bs4. This reflects changing run conditions; one cannot conclude from these two scenarios that adding noise speeds up the parser. Evaluating the effect of noise requires additional interleaved runs under more stable conditions.

| Products | Noise | KiB | lite | stream | scraper | selectolax | parsel | bs4+lxml | bs4+html.parser |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | False | 19.347 | 0.771 | 0.517 | 1.652 | 4.286 | 21.004 | 50.221 | 52.170 |
| 100 | True | 30.089 | 0.868 | 0.658 | 6.287 | 5.013 | 16.514 | 64.668 | 71.756 |
| 1000 | False | 197.657 | 9.925 | 6.654 | 26.157 | 58.984 | 259.803 | 590.035 | 625.488 |
| 1000 | True | 305.079 | 11.175 | 8.425 | 35.529 | 51.505 | 257.991 | 877.075 | 1118.851 |
| 10000 | False | 2015.060 | 110.219 | 77.309 | 244.790 | 465.774 | 2081.998 | 5897.177 | 6603.183 |
| 10000 | True | 3089.278 | 86.311 | 61.663 | 266.923 | 377.909 | 1744.584 | 6461.718 | 7381.433 |

## Comparison with previous v3 benchmark

v3/v6 ratio: greater than 1 means v6 is faster. Runs were performed on different days; changes in background load may affect the comparison.

| Products | Noise | lite | stream | scraper | selectolax (control) |
|---:|:---:|---:|---:|---:|---:|
| 100 | False | 1.13x | 2.00x | 1.03x | 0.82x |
| 100 | True | 1.19x | 1.79x | 0.42x | 0.71x |
| 1000 | False | 0.94x | 1.40x | 0.76x | 0.60x |
| 1000 | True | 0.86x | 1.39x | 0.77x | 0.74x |
| 10000 | False | 0.70x | 1.29x | 0.68x | 0.66x |
| 10000 | True | 1.10x | 2.14x | 1.07x | 1.13x |

## Measurement ranges, milliseconds

| Products | Noise | Implementation | Min | Median | Max |
|---:|:---:|---|---:|---:|---:|
| 100 | False | oxide_parse [lite] | 0.668 | 0.771 | 1.715 |
| 100 | False | oxide_parse [stream] | 0.485 | 0.517 | 1.609 |
| 100 | False | oxide_parse [scraper] | 1.435 | 1.652 | 2.136 |
| 100 | False | selectolax | 3.402 | 4.286 | 7.184 |
| 100 | False | parsel | 12.551 | 21.004 | 27.496 |
| 100 | False | bs4 + lxml | 41.423 | 50.221 | 55.993 |
| 100 | False | bs4 + html.parser | 44.476 | 52.170 | 69.020 |
| 100 | True | oxide_parse [lite] | 0.639 | 0.868 | 1.531 |
| 100 | True | oxide_parse [stream] | 0.530 | 0.658 | 0.735 |
| 100 | True | oxide_parse [scraper] | 2.139 | 6.287 | 11.344 |
| 100 | True | selectolax | 3.576 | 5.013 | 12.658 |
| 100 | True | parsel | 14.862 | 16.514 | 29.550 |
| 100 | True | bs4 + lxml | 54.262 | 64.668 | 109.871 |
| 100 | True | bs4 + html.parser | 60.731 | 71.756 | 125.676 |
| 1000 | False | oxide_parse [lite] | 8.344 | 9.925 | 16.945 |
| 1000 | False | oxide_parse [stream] | 5.639 | 6.654 | 16.600 |
| 1000 | False | oxide_parse [scraper] | 22.063 | 26.157 | 44.224 |
| 1000 | False | selectolax | 39.252 | 58.984 | 174.555 |
| 1000 | False | parsel | 178.028 | 259.803 | 388.091 |
| 1000 | False | bs4 + lxml | 480.231 | 590.035 | 2340.101 |
| 1000 | False | bs4 + html.parser | 534.810 | 625.488 | 794.799 |
| 1000 | True | oxide_parse [lite] | 10.152 | 11.175 | 26.163 |
| 1000 | True | oxide_parse [stream] | 6.724 | 8.425 | 10.466 |
| 1000 | True | oxide_parse [scraper] | 29.852 | 35.529 | 95.765 |
| 1000 | True | selectolax | 44.509 | 51.505 | 84.212 |
| 1000 | True | parsel | 190.104 | 257.991 | 668.086 |
| 1000 | True | bs4 + lxml | 791.994 | 877.075 | 1393.690 |
| 1000 | True | bs4 + html.parser | 983.261 | 1118.851 | 2620.097 |
| 10000 | False | oxide_parse [lite] | 62.232 | 110.219 | 186.456 |
| 10000 | False | oxide_parse [stream] | 50.088 | 77.309 | 90.110 |
| 10000 | False | oxide_parse [scraper] | 161.398 | 244.790 | 295.096 |
| 10000 | False | selectolax | 368.671 | 465.774 | 584.008 |
| 10000 | False | parsel | 1790.922 | 2081.998 | 2768.667 |
| 10000 | False | bs4 + lxml | 4314.565 | 5897.177 | 7245.353 |
| 10000 | False | bs4 + html.parser | 5140.809 | 6603.183 | 7651.274 |
| 10000 | True | oxide_parse [lite] | 70.251 | 86.311 | 102.477 |
| 10000 | True | oxide_parse [stream] | 53.503 | 61.663 | 100.522 |
| 10000 | True | oxide_parse [scraper] | 209.272 | 266.923 | 306.330 |
| 10000 | True | selectolax | 324.165 | 377.909 | 475.204 |
| 10000 | True | parsel | 1485.189 | 1744.584 | 2145.798 |
| 10000 | True | bs4 + lxml | 5680.964 | 6461.718 | 7182.355 |
| 10000 | True | bs4 + html.parser | 6811.810 | 7381.433 | 8211.559 |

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
