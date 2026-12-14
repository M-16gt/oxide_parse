# Benchmark methodology

The author runs the Rust Criterion suite on Windows. Linux and macOS jobs in GitHub Actions measure regressions on their own runners and publish separate artifacts.

## Workloads

| Criterion group | Input | Work performed |
| --- | --- | --- |
| `full_saved_html` | Two saved Rust Book pages | Extract all links in the main content. Every engine is checked against the same result. |
| `full_synthetic` | Catalogs with 100, 1,000 and 5,000 products | Parse the document and extract a record for every product. |
| `early_exit_without_full_parse` | The same saved pages | Read the page title with `stream` and stop after the capture completes. This is the **mode without full parsing**. |

See the [corpus provenance and license](../../crates/core/benches/corpus/README.md). Parsing and extraction are timed together. Compilation of the plan and output verification take place before timing. Throughput is reported for full-document workloads only. The early-exit report gives time per iteration.

## Run on Windows

```powershell
$env:CRITERION_HOME = "$PWD/target/criterion-author"
cargo bench -p oxide_parse-core --locked --features full --bench engines -- --confidence-level 0.95
python scripts/benchmark_report.py target/criterion-author --output target/criterion-author/REPORT.md
```

The command writes the English report (`REPORT.md`) and its Russian mirror (`REPORT.ru.md`) unless `--no-ru` is passed. Each report shows the bootstrap 95% confidence interval for each median. Rows use alphabetical order, including when intervals overlap. Previous reports remain available under [benchmarks](../../benchmarks).

## CI gate

On Ubuntu the benchmark command sets the glibc heap trim threshold (`MALLOC_TRIM_THRESHOLD_`) to 8 MiB for both revisions. With the default allocator policy, identical binaries on the 1,000-item stream catalog sometimes incurred hundreds of thousands of extra minor page faults. This setting isolates the comparison from that variation. It applies only to the benchmark command. Applications keep their own allocator settings, so timings on other systems can differ.

Both revisions run the same harness and saved corpus on the same runner. Cargo builds each revision in a separate target directory. The reference is the previous commit for a push or the base commit for a pull request. A manual run accepts a reference commit to check recovery against a known version. The gate fails when the lower bound of Criterion's 95% confidence interval for the relative change in mean time exceeds +15%. Each runner uploads the raw Criterion data and Markdown report even if the gate fails. First pushes and manual runs without a reference produce measurements only. Each scenario runs on the reference and then immediately on the candidate. The job checks that every listed scenario produced a comparison.
