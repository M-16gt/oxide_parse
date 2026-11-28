# cargo-fuzz Targets

This standalone crate provides `cargo-fuzz` targets for `oxide_parse-core` (excluded from the root workspace so standard builds do not pull in `libfuzzer-sys`).

## Targets

- `fuzz_tokenizer`: Fuzzes HTML and XML tokenization, attribute scanning, and HTML entity decoding.
- `fuzz_tree_builder`: Fuzzes `Events`, arena DOM construction (`Doc::parse` / `Doc::parse_xml`), preorder traversal, and Markdown rendering.
- `fuzz_css_parser`: Fuzzes `Selector::parse` and matching against both DOM and stream capabilities.
- `fuzz_xpath_parser`: Fuzzes XPath 1.0 parsing and evaluation over HTML and XML DOMs.
- `fuzz_ir_deser`: Fuzzes JSON/YAML IR deserialization (`Expr::from_json` / `Expr::from_yaml`), compilation across all backends, and extraction.
- `fuzz_diff_lite_scraper`: Differential fuzzer asserting:
  - `lite == stream` over arbitrary HTML inputs,
  - `auto == scraper` over arbitrary HTML inputs, and
  - `!has_dom_reparenting_quirk(html) ==> lite == scraper` on the structural probe schema.

## Usage

```bash
cargo +nightly fuzz list --fuzz-dir fuzz
cargo +nightly fuzz run --fuzz-dir fuzz fuzz_diff_lite_scraper
```
