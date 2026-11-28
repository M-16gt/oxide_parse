# Oxide Parse Criterion benchmark

Platform Windows 11 (AMD64).

Time per iteration. Rows are alphabetical within each group.
Groups with overlapping intervals have no inferred ordering.

## Early exit (режим без полного разбора)

| Scenario | Median (µs) | 95% CI (µs) | Mean change [95% CI] |
| --- | ---: | ---: | ---: |
| iterators | 4.186 | [3.900, 4.450] | — |
| ownership | 4.211 | [3.989, 4.900] | — |

## full_saved_html

| Scenario | Median (µs) | 95% CI (µs) | Mean change [95% CI] |
| --- | ---: | ---: | ---: |
| lite/iterators | 151.120 | [143.511, 170.947] | — |
| lite/ownership | 206.032 | [199.133, 218.922] | — |
| scraper/iterators | 1005.017 | [987.783, 1090.461] | — |
| scraper/ownership | 1379.425 | [1301.052, 1480.623] | — |
| stream/iterators | 157.792 | [150.521, 170.171] | — |
| stream/ownership | 236.836 | [221.848, 239.582] | — |

## full_synthetic

| Scenario | Median (µs) | 95% CI (µs) | Mean change [95% CI] |
| --- | ---: | ---: | ---: |
| lite/100 | 910.360 | [887.562, 940.761] | — |
| lite/1000 | 10460.475 | [10205.393, 10849.223] | — |
| lite/5000 | 53102.875 | [51156.475, 56444.100] | — |
| scraper/100 | 3150.327 | [3050.172, 3485.869] | — |
| scraper/1000 | 41537.075 | [40185.925, 43367.950] | — |
| scraper/5000 | 169064.000 | [163487.650, 176944.450] | — |
| stream/100 | 1214.657 | [1100.689, 1328.603] | — |
| stream/1000 | 9430.234 | [9029.999, 10234.230] | — |
| stream/5000 | 47144.450 | [45020.283, 49492.717] | — |
