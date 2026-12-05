# Цели cargo-fuzz

Этот автономный крейт предоставляет цели `cargo-fuzz` для `oxide_parse-core` (он исключён из корневого workspace, чтобы обычные сборки не подтягивали `libfuzzer-sys`).

## Цели

- `fuzz_tokenizer`: фаззинг токенизации HTML и XML, сканирования атрибутов и декодирования HTML-сущностей.
- `fuzz_tree_builder`: фаззинг `Events`, построения arena DOM (`Doc::parse` / `Doc::parse_xml`), прямого обхода дерева (preorder) и рендеринга в Markdown.
- `fuzz_css_parser`: фаззинг `Selector::parse` и сопоставления с учётом возможностей как DOM-, так и потокового движка.
- `fuzz_xpath_parser`: фаззинг разбора и вычисления XPath 1.0 поверх HTML- и XML-DOM.
- `fuzz_ir_deser`: фаззинг десериализации IR из JSON/YAML (`Expr::from_json` / `Expr::from_yaml`), компиляции на всех бэкендах и извлечения данных.
- `fuzz_diff_lite_scraper`: дифференциальный фаззер, проверяющий:
  - `lite == stream` на произвольных входных HTML-данных,
  - `auto == scraper` на произвольных входных HTML-данных, а также
  - `!has_dom_reparenting_quirk(html) ==> lite == scraper` на структурной тестовой схеме.

## Использование

```bash
cargo +nightly fuzz list --fuzz-dir fuzz
cargo +nightly fuzz run --fuzz-dir fuzz fuzz_diff_lite_scraper
```
