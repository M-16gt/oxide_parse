# Paired Benchmark of oxide_parse v8.2.1 and v8.3

v8.2.1 is taken from commit `36112e0`. v8.3 is taken from the working copy with fixes.
Both builds are release/full, Windows x64, Rust 1.99.1, and a single CPython 3.13.7.

For each scenario, 16 rounds were executed. Half of the rounds used ABBA order and half used BAAB, where A is v8.2.1 and B is v8.3. Scenario order was shuffled. Two observations of each version were averaged within a round. Time includes extraction and Python result creation. Process startup, plan compilation, HTML generation, garbage collection, and result verification are outside the timer.

Input bytes and results were pairwise verified by SHA-256. Binary extensions have different hashes. The configuration did not lock CPU frequencies or background load.

| Scenario / engine | v8.2.1, ms | v8.3, ms | Time change, pair median | Middle 50% of pairs | v8.3 faster |
|---|---:|---:|---:|---:|---:|
| catalog-100-noise-0/lite | 0.526 | 0.514 | -1.7% | -4.6% … +1.7% | 10/16 |
| catalog-100-noise-0/scraper | 1.634 | 1.655 | -0.2% | -5.0% … +4.6% | 9/16 |
| catalog-100-noise-0/stream | 0.464 | 0.475 | -0.4% | -2.5% … +2.7% | 8/16 |
| catalog-100-noise-1/lite | 0.818 | 0.811 | -0.9% | -3.6% … +2.0% | 9/16 |
| catalog-100-noise-1/scraper | 4.046 | 3.978 | -1.2% | -5.2% … +2.0% | 10/16 |
| catalog-100-noise-1/stream | 0.854 | 0.838 | +0.9% | -2.5% … +3.2% | 6/16 |
| catalog-1000-noise-0/lite | 5.467 | 5.513 | +2.5% | -0.6% … +7.4% | 5/16 |
| catalog-1000-noise-0/scraper | 18.012 | 18.095 | -2.7% | -6.1% … +4.5% | 9/16 |
| catalog-1000-noise-0/stream | 5.174 | 5.196 | +1.0% | -4.2% … +3.6% | 7/16 |
| catalog-1000-noise-1/lite | 9.962 | 9.992 | +1.1% | -2.4% … +7.0% | 7/16 |
| catalog-1000-noise-1/scraper | 46.740 | 48.152 | -0.3% | -5.7% … +5.8% | 8/16 |
| catalog-1000-noise-1/stream | 8.350 | 8.268 | +1.3% | -1.1% … +3.0% | 5/16 |
| catalog-10000-noise-0/lite | 61.421 | 62.670 | -1.1% | -3.2% … +3.1% | 9/16 |
| catalog-10000-noise-0/scraper | 193.810 | 194.632 | -1.7% | -5.7% … +12.2% | 9/16 |
| catalog-10000-noise-0/stream | 51.446 | 52.976 | -0.9% | -3.7% … +6.9% | 9/16 |
| catalog-10000-noise-1/lite | 101.757 | 103.443 | +3.4% | -8.8% … +10.0% | 6/16 |
| catalog-10000-noise-1/scraper | 483.554 | 480.608 | -1.7% | -5.9% … +0.4% | 11/16 |
| catalog-10000-noise-1/stream | 83.389 | 86.819 | -0.7% | -5.0% … +12.3% | 9/16 |
| hybrid-json/lite | 4.076 | 4.420 | +6.3% | +2.9% … +9.8% | 3/16 |
| hybrid-json/scraper | 5.328 | 5.563 | +3.9% | -0.5% … +8.2% | 5/16 |
| hybrid-json/stream | 5.423 | 5.328 | +0.7% | -6.2% … +6.0% | 8/16 |
| text-without/auto | 11.488 | 2.510 | -78.2% | -79.6% … -77.0% | 16/16 |
| text-without/lite | 2.452 | 3.129 | +25.4% | +15.6% … +35.7% | 0/16 |
| text-without/scraper | 10.935 | 12.019 | +7.9% | +4.4% … +14.8% | 2/16 |
| text-without/stream | — | 2.540 | — | — | — |

A negative percentage means a time reduction. Changes are computed within each round, so they may differ from the ratio of the two displayed medians. The middle 50% interval describes measurement spread.

For `text-without`, the `auto` backend switched from `scraper` to `stream`. In v8.2.1, explicit `stream` rejects this schema.

Raw measurements and benchmark code are saved locally in .migration/paired-v8_3/.
