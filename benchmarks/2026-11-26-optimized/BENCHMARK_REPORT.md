# `oxide_parse` Full Benchmark Report — 2026-11-26

## Environment & Library Versions
- **OS / Platform:** `Windows-11-10.0.26200-SP0`
- **CPU / Cores:** `Intel64 Family 6 Model 190 Stepping 0, GenuineIntel` (4 logical cores)
- **Python:** `3.13.7 (tags/v3.13.7:bcee1c3, Aug 14 2025, 14:15:11) [MSC v.1944 64 bit (AMD64)]`
- **Run parameters:** `repeat=5`, `cooldown=0.5s`
- **Detected libraries:**
  - `bs4`: **4.15.0**
  - `crawl4ai`: **local-strategy**
  - `frostwork`: **0.2.2**
  - `html2text`: **2025.4.15**
  - `lxml`: **6.1.3**
  - `markdownify`: **1.2.4**
  - `oxide_parse`: **0.9.0**
  - `parsel`: **1.12.1**
  - `scrapling`: **0.5.1**
  - `selectolax`: **1.0.2**

## 1. Summary Table: Catalog Scaling (Medians, ms)
| Items | Noise | KiB | oxide_parse [scraper] | oxide_parse [lite] | oxide_parse [stream] | selectolax [lexbor] | frostwork | lxml [direct] | parsel | scrapling | bs4 + lxml |
|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | False | 24.6 | 1.859 | 0.653 | **0.589** | 3.595 | 0.974 | 7.417 | 19.017 | 31.172 | 49.615 |
| 100 | True | 61.0 | 5.155 | **1.105** | 1.305 | 5.470 | 2.178 | 16.700 | 33.500 | 47.854 | 136.368 |
| 1000 | False | 249.4 | 24.496 | 8.394 | **5.046** | 38.274 | 10.813 | 74.701 | 222.323 | 268.490 | 497.114 |
| 1000 | True | 613.7 | 51.266 | 11.049 | **9.471** | 52.763 | 15.567 | 114.567 | 232.329 | 292.418 | 1086.646 |

### `extract` vs `run_native` Comparison

Median deltas estimate Python object construction overhead. `run_native` also counts output values and frees the Rust `Value`, so negative deltas can appear on noisy runs.

| Items | Noise | Engine | extract (ms) | run_native (ms) | Delta (ms) |
|---:|:---:|---|---:|---:|---:|
| 100 | False | `scraper` | 2.040 | 2.244 | -0.204 |
| 100 | False | `lite` | 0.772 | 0.773 | -0.001 |
| 100 | False | `stream` | 0.609 | 0.614 | -0.005 |
| 100 | True | `scraper` | 5.450 | 7.422 | -1.972 |
| 100 | True | `lite` | 0.896 | 0.810 | 0.086 |
| 100 | True | `stream` | 0.995 | 0.869 | 0.126 |
| 1000 | False | `scraper` | 24.989 | 23.854 | 1.136 |
| 1000 | False | `lite` | 8.400 | 8.212 | 0.188 |
| 1000 | False | `stream` | 7.747 | 7.119 | 0.628 |
| 1000 | True | `scraper` | 56.148 | 74.211 | -18.063 |
| 1000 | True | `lite` | 12.446 | 9.947 | 2.499 |
| 1000 | True | `stream` | 7.844 | 7.182 | 0.662 |

## 2. Scenario Results
### Early-Exit Head + 1st Offer on 1591 KiB page
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream]` | **0.093** | 0.075 | 0.058 | 1.309 | x1.00 |
| `oxide_parse [lite]` | **11.552** | 9.088 | 6.255 | 19.911 | x123.55 |
| `selectolax [lexbor]` | **32.797** | 25.191 | 9.292 | 49.498 | x350.77 |
| `oxide_parse [scraper]` | **94.230** | 67.441 | 23.059 | 114.080 | x1007.81 |
| `lxml [direct]` | **247.589** | 168.087 | 70.724 | 296.814 | x2648.01 |
| `parsel` | **263.982** | 240.260 | 36.122 | 295.232 | x2823.33 |

### Deep DOM (depth=25, 400 blocks, :not/:nth-child/[attr^=]) (149.1 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **2.459** | 2.360 | 5.388 | 8.151 | x1.00 |
| `oxide_parse [stream]` | **3.245** | 2.698 | 0.469 | 69.299 | x1.32 |
| `selectolax [lexbor]` | **6.692** | 4.170 | 0.794 | 18.701 | x2.72 |
| `oxide_parse [scraper]` | **17.852** | 9.961 | 4.535 | 48.094 | x7.26 |
| `parsel` | **74.286** | 43.653 | 28.122 | 165.101 | x30.21 |

### XPath 1.0 (contains, following-sibling, parent, count on 600 rows) (123.6 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **10.041** | 8.266 | 1.984 | 12.285 | x1.00 |
| `oxide_parse [scraper]` | **20.104** | 18.410 | 10.759 | 34.692 | x2.00 |
| `lxml [xpath]` | **24.421** | 21.735 | 10.428 | 34.297 | x2.43 |
| `parsel [xpath]` | **32.980** | 31.401 | 6.147 | 39.248 | x3.28 |

### Hybrid HTML + __NEXT_DATA__ JSON (1000 items, 124.9 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `selectolax + json.loads` | **2.354** | 2.102 | 0.792 | 3.282 | x1.00 |
| `oxide_parse [lite]` | **2.922** | 2.558 | 0.480 | 4.404 | x1.24 |
| `oxide_parse [stream]` | **3.844** | 2.898 | 2.946 | 6.570 | x1.63 |
| `oxide_parse [scraper]` | **7.559** | 3.594 | 7.384 | 19.621 | x3.21 |
| `lxml + json.loads` | **9.518** | 6.066 | 2.805 | 14.295 | x4.04 |

### Dirty Text + Entities + Subtree Exclusion (600 blocks, 207.6 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **3.026** | 2.456 | 3.178 | 5.933 | x1.00 |
| `oxide_parse [stream]` | **3.777** | 2.426 | 3.087 | 7.218 | x1.25 |
| `selectolax [strip_tags]` | **5.994** | 3.785 | 2.618 | 7.345 | x1.98 |
| `oxide_parse [scraper]` | **15.104** | 12.950 | 5.541 | 34.058 | x4.99 |
| `bs4 + lxml [decompose]` | **239.181** | 193.481 | 28.493 | 280.059 | x79.05 |

### Batch 32 docs x 500 noisy products (9813 KiB total)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream] extract_many (Rayon)` | **42.677** | 39.261 | 11.088 | 53.819 | x1.00 |
| `oxide_parse [lite] extract_many (Rayon)` | **55.461** | 48.853 | 10.987 | 86.038 | x1.30 |
| `oxide_parse [stream] sequential loop` | **128.236** | 108.561 | 39.156 | 165.521 | x3.00 |
| `oxide_parse [lite] sequential loop` | **144.111** | 131.417 | 12.155 | 156.859 | x3.38 |
| `oxide_parse [scraper] extract_many (Rayon)` | **325.516** | 240.371 | 89.036 | 414.274 | x7.63 |
| `selectolax [lexbor] sequential loop` | **627.747** | 537.112 | 119.873 | 763.804 | x14.71 |
| `oxide_parse [scraper] sequential loop` | **988.544** | 865.507 | 143.570 | 1134.537 | x23.16 |

### HTML -> Markdown for RAG (300 blocks, 103.5 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **1.456** | 1.115 | 0.427 | 2.926 | x1.00 |
| `oxide_parse [scraper]` | **6.188** | 4.804 | 0.580 | 9.221 | x4.25 |
| `html2text` | **121.641** | 106.763 | 8.935 | 145.090 | x83.54 |
| `markdownify` | **202.085** | 153.598 | 46.647 | 222.295 | x138.79 |

### Scrapling Bench: 5000 Nested Elements (408.5 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream]` | **4.887** | 3.856 | 0.777 | 8.074 | x1.00 |
| `frostwork` | **6.816** | 5.346 | 4.304 | 14.596 | x1.39 |
| `oxide_parse [lite]` | **7.259** | 5.023 | 5.294 | 10.825 | x1.49 |
| `selectolax [lexbor]` | **10.022** | 8.857 | 3.597 | 15.035 | x2.05 |
| `oxide_parse [scraper]` | **29.883** | 25.657 | 19.563 | 55.279 | x6.12 |
| `lxml [direct]` | **49.401** | 43.830 | 8.843 | 72.082 | x10.11 |
| `parsel` | **132.797** | 110.349 | 25.693 | 162.231 | x27.17 |
| `scrapling` | **141.414** | 107.085 | 10.582 | 178.877 | x28.94 |
| `bs4 + lxml` | **503.074** | 423.808 | 11.758 | 528.484 | x102.95 |

### Scrapling Bench: find_similar vs adaptive list on 500 cards (52.2 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite] (adaptive list)` | **6.108** | 5.841 | 0.316 | 32.183 | x1.00 |
| `oxide_parse [scraper] (adaptive list)` | **10.331** | 9.169 | 0.640 | 14.646 | x1.69 |
| `scrapling [find_similar]` | **42.787** | 41.090 | 1.165 | 43.580 | x7.00 |

### Selectolax Bench: Strip script/style + body text + 800 links (83.9 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream]` | **1.258** | 0.985 | 0.877 | 1.980 | x1.00 |
| `oxide_parse [lite]` | **1.825** | 1.157 | 0.644 | 2.865 | x1.45 |
| `selectolax [lexbor]` | **2.426** | 1.665 | 1.173 | 4.229 | x1.93 |
| `oxide_parse [scraper]` | **8.486** | 3.898 | 5.738 | 12.786 | x6.74 |
| `lxml [direct]` | **12.959** | 8.878 | 3.645 | 20.728 | x10.30 |
| `parsel` | **22.886** | 14.693 | 3.140 | 24.623 | x18.19 |
| `bs4 + lxml` | **117.332** | 87.808 | 6.230 | 120.739 | x93.25 |

### Frostwork Bench: Grouped Page (header + 2000 offers, 334.2 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream]` | **8.335** | 6.668 | 0.804 | 12.387 | x1.00 |
| `oxide_parse [lite]` | **11.419** | 10.035 | 2.088 | 16.224 | x1.37 |
| `frostwork` | **15.931** | 13.976 | 5.656 | 20.262 | x1.91 |
| `oxide_parse [scraper]` | **32.599** | 27.793 | 2.998 | 34.973 | x3.91 |
| `selectolax [lexbor]` | **67.383** | 52.315 | 28.517 | 159.581 | x8.08 |
| `parsel` | **235.312** | 193.456 | 33.978 | 279.433 | x28.23 |
| `scrapling` | **334.306** | 272.529 | 39.645 | 361.453 | x40.11 |

### Frostwork Bench: first_only Early Exit (1591 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream]` | **0.076** | 0.072 | 0.003 | 0.123 | x1.00 |
| `frostwork [first_only]` | **0.242** | 0.227 | 0.085 | 0.373 | x3.20 |
| `oxide_parse [lite]` | **8.741** | 7.034 | 0.711 | 9.156 | x115.47 |
| `selectolax [lexbor]` | **16.959** | 15.377 | 1.663 | 28.768 | x224.03 |
| `oxide_parse [scraper]` | **57.941** | 56.826 | 0.894 | 66.223 | x765.40 |
| `parsel` | **195.219** | 173.233 | 9.898 | 244.390 | x2578.85 |

### Parsel/Scrapy Quotes Bench (500 quotes with nested tags, 153.0 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **4.440** | 3.902 | 0.475 | 7.026 | x1.00 |
| `frostwork` | **7.492** | 4.263 | 0.981 | 11.346 | x1.69 |
| `oxide_parse [scraper]` | **14.040** | 10.227 | 4.963 | 16.298 | x3.16 |
| `selectolax [lexbor]` | **24.082** | 16.504 | 19.280 | 42.132 | x5.42 |
| `lxml [direct]` | **62.958** | 39.773 | 41.651 | 86.210 | x14.18 |
| `parsel` | **103.280** | 67.311 | 7.380 | 129.440 | x23.26 |
| `scrapling` | **115.267** | 99.800 | 52.748 | 168.444 | x25.96 |
| `bs4 + lxml` | **387.203** | 261.836 | 58.851 | 433.051 | x87.20 |

### Crawl4AI Nested E-commerce Catalog (30x4 products, 92.9 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **6.425** | 4.550 | 1.050 | 6.828 | x1.00 |
| `oxide_parse [scraper]` | **16.131** | 10.533 | 8.327 | 23.784 | x2.51 |
| `selectolax [lexbor]` | **23.902** | 19.313 | 4.911 | 27.013 | x3.72 |
| `parsel` | **86.763** | 73.888 | 13.989 | 125.611 | x13.50 |
| `crawl4ai [JsonXPath]` | **189.883** | 140.340 | 15.104 | 215.103 | x29.55 |
| `crawl4ai [JsonCss]` | **462.251** | 339.375 | 151.872 | 528.136 | x71.94 |


## Skipped Implementations

- `selectolax [modest]` — Modest backend is deprecated since selectolax 1.0. The engine has not been updated since 2021, while lexbor has been available since 2021 and is actively developed. Modest is outdated, not maintained, contains bugs and does not follow modern HTML5 standards. Please use lexbor backend instead: `from selectolax.lexbor import LexborHTMLParser`. The APIs are nearly identical, so in most projects swapping the import is all that's needed.

One warmup run, randomized order per round, GC run before timing, and all outputs verified. Cooldown pauses run between scenario groups. Sizes are in UTF-8 bytes.

OS background load, thermals, and CPU clocks were not pinned. `--quick` checks functionality on smaller catalogs.
