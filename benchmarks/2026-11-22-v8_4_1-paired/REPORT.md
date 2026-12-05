# Paired Benchmark of oxide_parse v8.3 and v8.4.1

v8.3 is taken from commit `5074b69`. v8.4.1 is taken from the working copy with fixes.
Both builds are release/full, Windows x64, Rust 1.99.1, and a single CPython 3.13.7.

For each scenario, 16 rounds were executed. Half of the rounds used ABBA order and half used BAAB, where A is v8.3 and B is v8.4.1. Scenario order was shuffled. Two observations of each version were averaged within a round. Time includes extraction and Python result creation. Process startup, plan compilation, HTML generation, garbage collection, and result verification are outside the timer.

Input bytes and results were pairwise verified by SHA-256. Binary extensions have different hashes. The configuration did not lock CPU frequencies or background load.

| Scenario / engine | v8.3, ms | v8.4.1, ms | Time change, pair median | Middle 50% of pairs | v8.4.1 faster |
|---|---:|---:|---:|---:|---:|
| catalog-100-noise-0/lite | 0.655 | 0.666 | +2.9% | -2.5% … +6.3% | 6/16 |
| catalog-100-noise-0/scraper | 2.232 | 2.273 | +3.5% | -0.7% … +5.5% | 5/16 |
| catalog-100-noise-0/stream | 0.584 | 0.617 | +2.8% | -0.8% … +9.7% | 5/16 |
| catalog-100-noise-1/lite | 1.120 | 1.085 | -0.3% | -10.4% … +4.0% | 8/16 |
| catalog-100-noise-1/scraper | 5.404 | 5.821 | +5.1% | +0.5% … +11.5% | 4/16 |
| catalog-100-noise-1/stream | 1.016 | 1.041 | +2.1% | -1.5% … +6.4% | 6/16 |
| catalog-1000-noise-0/lite | 7.006 | 7.340 | +2.6% | +0.4% … +4.6% | 3/16 |
| catalog-1000-noise-0/scraper | 25.735 | 24.763 | -0.1% | -3.4% … +2.5% | 9/16 |
| catalog-1000-noise-0/stream | 6.139 | 6.415 | +4.8% | +2.6% … +9.3% | 3/16 |
| catalog-1000-noise-1/lite | 12.836 | 12.951 | +1.6% | -4.1% … +4.4% | 7/16 |
| catalog-1000-noise-1/scraper | 68.843 | 67.706 | -0.1% | -5.7% … +8.4% | 8/16 |
| catalog-1000-noise-1/stream | 10.796 | 10.996 | +4.1% | -0.3% … +10.6% | 4/16 |
| catalog-10000-noise-0/lite | 80.624 | 82.816 | +4.8% | -1.3% … +10.7% | 5/16 |
| catalog-10000-noise-0/scraper | 263.657 | 285.135 | +3.3% | -4.2% … +12.8% | 6/16 |
| catalog-10000-noise-0/stream | 67.248 | 72.898 | +3.1% | -4.3% … +10.8% | 6/16 |
| catalog-10000-noise-1/lite | 135.149 | 144.939 | +5.5% | +0.3% … +8.3% | 4/16 |
| catalog-10000-noise-1/scraper | 686.572 | 705.835 | +8.9% | -2.0% … +13.4% | 6/16 |
| catalog-10000-noise-1/stream | 116.146 | 117.973 | +2.8% | -1.4% … +6.8% | 6/16 |
| hybrid-json/lite | 4.859 | 4.925 | -0.2% | -4.0% … +4.6% | 8/16 |
| hybrid-json/scraper | 6.860 | 6.849 | +1.7% | -1.5% … +5.6% | 5/16 |
| hybrid-json/stream | 7.028 | 6.837 | +0.7% | -1.0% … +2.6% | 6/16 |
| text-without/auto | 3.438 | 3.390 | -3.7% | -5.2% … -0.9% | 12/16 |
| text-without/lite | 4.082 | 3.784 | -7.3% | -8.7% … -3.2% | 15/16 |
| text-without/scraper | 16.851 | 16.128 | -0.7% | -5.4% … +2.8% | 9/16 |
| text-without/stream | 3.271 | 3.397 | +0.7% | -3.6% … +3.0% | 7/16 |

A negative percentage means a time reduction. Changes are computed within each round, so they may differ from the ratio of the two displayed medians. The middle 50% interval describes measurement spread.


Raw measurements and scripts are saved locally in .migration/paired-v8_4_1/.

## Batch Repair of Eight Fields in One Container

| API | Callback calls | Total JSON size | Median local time |
|---|---:|---:|---:|
| `repair` | 8 | 16 442 bytes | 1.538 ms |
| `repair_batch` | 1 | 3 906 bytes | 1.208 ms |

32 alternating rounds on v8.4.1. Both modes extracted the same eight values.
Time includes parsing, repair, and callback argument serialization. The callback returned
predefined selectors. Network time, model response generation, and token count were not measured.

## Build Checks

- Rust full — 106 tests passed.
- Rust scraper-only and lite-only — both `cargo check` passed.
- Windows release/full wheel — 1200 Python tests passed, 196 skipped, 13 expected failures.
- Conformance — 0 FAIL and 0 ERROR. Pre-commit and mypy passed.
- Additionally verified 64 and 65 consecutive `follow` calls, 80-level deep JSON,
  and an async batch where one selector is accepted immediately while the second keeps its ID and receives
  the CSS parser message before retry.
