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

## 2. Scenario Results
### HTML -> Markdown for RAG (300 blocks, 103.5 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **1.299** | 1.143 | 0.148 | 2.363 | x1.00 |
| `oxide_parse [scraper]` | **5.780** | 4.923 | 2.164 | 9.882 | x4.45 |
| `html2text` | **101.686** | 99.596 | 10.075 | 118.762 | x78.28 |
| `markdownify` | **165.929** | 151.305 | 25.120 | 208.987 | x127.74 |

### Scrapling Bench: 5000 Nested Elements (408.5 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **7.331** | 5.226 | 0.865 | 8.200 | x1.00 |
| `oxide_parse [stream]` | **7.464** | 5.047 | 2.891 | 8.896 | x1.02 |
| `frostwork` | **10.103** | 8.838 | 1.396 | 14.885 | x1.38 |
| `selectolax [lexbor]` | **13.029** | 11.050 | 6.497 | 18.968 | x1.78 |
| `oxide_parse [scraper]` | **30.126** | 26.981 | 9.800 | 71.159 | x4.11 |
| `lxml [direct]` | **63.760** | 55.502 | 3.602 | 92.932 | x8.70 |
| `parsel` | **146.833** | 125.916 | 40.060 | 187.166 | x20.03 |
| `scrapling` | **148.768** | 113.348 | 36.860 | 184.937 | x20.29 |
| `bs4 + lxml` | **557.566** | 489.065 | 107.587 | 1504.964 | x76.05 |

### Scrapling Bench: find_similar vs adaptive list on 500 cards (52.2 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite] (adaptive list)` | **8.610** | 7.594 | 0.364 | 9.968 | x1.00 |
| `oxide_parse [scraper] (adaptive list)` | **10.379** | 8.630 | 2.068 | 17.535 | x1.21 |
| `scrapling [find_similar]` | **48.261** | 46.677 | 14.326 | 75.409 | x5.60 |

### Selectolax Bench: Strip script/style + body text + 800 links (83.9 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream]` | **1.097** | 0.996 | 2.011 | 3.884 | x1.00 |
| `oxide_parse [lite]` | **1.273** | 1.115 | 0.153 | 3.089 | x1.16 |
| `selectolax [lexbor]` | **2.105** | 2.075 | 0.330 | 2.844 | x1.92 |
| `oxide_parse [scraper]` | **4.103** | 3.611 | 0.367 | 6.618 | x3.74 |
| `lxml [direct]` | **11.093** | 8.821 | 3.822 | 18.740 | x10.11 |
| `parsel` | **15.493** | 13.992 | 1.273 | 17.199 | x14.12 |
| `bs4 + lxml` | **97.628** | 91.337 | 7.129 | 102.408 | x88.95 |

### Frostwork Bench: Grouped Page (header + 2000 offers, 334.2 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [stream]` | **8.274** | 7.386 | 2.266 | 10.603 | x1.00 |
| `oxide_parse [lite]` | **13.161** | 9.809 | 0.316 | 13.681 | x1.59 |
| `frostwork` | **14.570** | 12.822 | 2.951 | 18.810 | x1.76 |
| `oxide_parse [scraper]` | **33.317** | 30.573 | 4.256 | 85.847 | x4.03 |
| `selectolax [lexbor]` | **48.678** | 46.944 | 14.226 | 110.880 | x5.88 |
| `parsel` | **217.929** | 183.254 | 54.429 | 277.849 | x26.34 |
| `scrapling` | **346.783** | 273.623 | 89.991 | 414.063 | x41.91 |

### Frostwork Bench: first_only Early Exit (1591 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `frostwork [first_only]` | **0.335** | 0.257 | 0.228 | 1.875 | x1.00 |
| `oxide_parse [stream]` | **1.787** | 1.145 | 0.469 | 3.287 | x5.33 |
| `oxide_parse [lite]` | **12.224** | 9.496 | 3.680 | 14.093 | x36.48 |
| `selectolax [lexbor]` | **29.069** | 27.140 | 6.295 | 41.164 | x86.75 |
| `oxide_parse [scraper]` | **65.589** | 58.628 | 11.635 | 85.082 | x195.73 |
| `parsel` | **244.615** | 218.865 | 26.483 | 249.042 | x729.98 |

### Parsel/Scrapy Quotes Bench (500 quotes with nested tags, 153.0 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **4.022** | 3.469 | 0.571 | 4.248 | x1.00 |
| `frostwork` | **4.594** | 4.240 | 1.240 | 5.970 | x1.14 |
| `oxide_parse [scraper]` | **12.218** | 11.636 | 1.861 | 14.477 | x3.04 |
| `selectolax [lexbor]` | **19.090** | 17.665 | 1.085 | 32.831 | x4.75 |
| `lxml [direct]` | **49.112** | 46.748 | 4.044 | 61.191 | x12.21 |
| `parsel` | **76.738** | 69.594 | 7.387 | 78.852 | x19.08 |
| `scrapling` | **130.845** | 111.580 | 23.139 | 143.160 | x32.53 |
| `bs4 + lxml` | **272.403** | 271.216 | 1.745 | 305.771 | x67.73 |

### Crawl4AI Nested E-commerce Catalog (30x4 products, 92.9 KiB)
| Implementation | Median (ms) | Min (ms) | IQR (ms) | Max (ms) | Ratio vs Leader |
|---|---:|---:|---:|---:|---:|
| `oxide_parse [lite]` | **3.958** | 3.706 | 0.314 | 5.196 | x1.00 |
| `oxide_parse [scraper]` | **9.244** | 7.889 | 0.663 | 13.423 | x2.34 |
| `selectolax [lexbor]` | **17.066** | 15.960 | 2.085 | 18.713 | x4.31 |
| `parsel` | **69.400** | 63.701 | 5.606 | 72.975 | x17.54 |
| `crawl4ai [JsonXPath]` | **120.854** | 117.287 | 3.054 | 138.818 | x30.54 |
| `crawl4ai [JsonCss]` | **334.872** | 253.897 | 90.839 | 389.298 | x84.61 |


## Skipped Implementations


One warmup run, randomized order per round, GC run before timing, and all outputs verified. Cooldown pauses run between scenario groups. Sizes are in UTF-8 bytes.

OS background load, thermals, and CPU clocks were not pinned. `--quick` checks functionality on smaller catalogs.
