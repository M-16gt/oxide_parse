# v8.5 — Checks and Paired Benchmark with v8.4.1

Verified on Windows x64: release/full wheel, 110 Rust tests, and 1204 Python tests.
In pytest, 196 skipped and 13 expected failures were recorded. Conformance returned 0 FAIL and 0 ERROR.
Separate `engine-scraper` and `engine-lite` builds, pre-commit, mypy, and IR generation check passed.

The paired benchmark was run on two separate release wheels with Python 3.13.7. Across 16 rounds,
version order alternated between ABBA and BAAB. Input HTML and extraction results
were verified by SHA-256 across all six scenarios. Schema compilation time and result verification
are excluded. Spread is reported as the middle 50% of pairs, without controlling background load or CPU frequencies.

| Scenario | v8.4.1, ms | v8.5, ms | Paired time change | Middle 50% of pairs |
|---|---:|---:|---:|---:|
| Markdown, lite | 1.533 | 1.366 | −9.1% | −11.5% … −3.7% |
| Markdown, scraper | 6.845 | 7.013 | −3.6% | −6.8% … +5.1% |
| Metadata, auto | 81.894 | 1.432 | −98.1% | −98.4% … −98.0% |
| Text with without, lite | 3.185 | 3.326 | +4.5% | +0.4% … +9.7% |
| Text with without, scraper | 17.062 | 16.044 | −3.7% | −9.3% … +6.3% |
| Text with without, stream | 3.071 | 3.017 | +0.4% | −5.9% … +5.4% |

Percentages are computed within each round, then the median is taken. A negative value
means a time reduction. Therefore, percentages may differ from the ratio of the two
displayed medians. In the metadata scenario on 875 083-byte HTML, `auto` switched
from `scraper` to `stream`. The scenario reads a single `og:title` from `head`.

In a separate Markdown comparison on 300 blocks and seven repeats, medians were
1.513 ms for lite, 7.259 ms for scraper, 140.451 ms for html2text, and 197.353 ms for markdownify.
All implementations extracted the expected text. Byte-identical Markdown was verified
between oxide_parse engines. Formatting of other libraries may differ.
