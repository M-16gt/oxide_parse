# CLAUDE.md — Контракт репозитория для `oxide_parse`

[English](CLAUDE.md) | Русский

## Архитектура слоёв

```text
Python DSL (T)  ──to_ir──►  IR (JSON/YAML)  ──Plan::compile──►  Eval<Dom> / StreamPlan
python/oxide_parse/         crates/core/src/ir.rs                crates/core/src/
```

- `crates/core/src/`: чистое ядро на Rust с нулевым I/O и без зависимостей от Python.
  - `ir.rs` — определения AST `Expr` и `Op` (serde).
  - `plan.rs` — компиляция, дедупликация селекторов, локальные оптимизации (`select | text -> select_first | text`, `parse_json | key -> json_path`), `explain()`.
  - `exec.rs` — обобщённый исполнитель поверх `trait Dom`, конечный автомат `Session` (загрузки `follow` / `paginate` + ремонты `adaptive`), кэши `json_cache` и `js_json`.
  - `markup/` — общий токенизатор без копирования (zero-copy), правила построения HTML-дерева (`events`), парсер CSS и arena DOM (`lite` и `stream`).
  - `xpath/` — общий вычислитель XPath 1.0 поверх `Dom`.
  - `adaptive.rs` — отпечатки элементов, релокация по сходству, `MemoryStore` и `FileStore`.
  - `engines/` — движки под cargo-фичами (`scraper`, `lite`, `stream`, `json`), реестр в `engine.rs`.
- `crates/py/src/lib.rs`: биндинги PyO3 (`Plan`, `Session`, `engines()`, `distill()`, Rayon `extract_batch` / `extract_many` с освобождением GIL).
- `python/oxide_parse/`: `expr.py` (DSL), `plan.py` (синхронные/асинхронные драйверы, сохранение состояния), `decompile.py` (IR в Python), `ir_spec.py` + `ir.schema.json` (валидатор и JSON Schema), `migrate.py` (детерминированные конвертеры), `prompts.py` (тексты промптов), `__main__.py` (CLI).

## Обязательные инварианты

1. **Нулевой I/O в ядре:** ни Rust-крейт, ни `oxide_parse` в Python никогда не выполняют сетевых запросов и не вызывают LLM самостоятельно. `follow`, `paginate` и `repair` порождают запросы через `Session` или пользовательские колбэки.
2. **Распространение Null:** отсутствующие элементы или входные значения `None` вычисляются в `None` без выброса исключений. Только `.required()` и `.default(...)` принимают решение об отсутствующих значениях. Ошибки извлечения всегда содержат путь (`$.items[3].price`).
3. **Паритет движков:** для любой потоковой схемы `stream`, `lite` и `scraper` обязаны возвращать идентичные результаты (проверяется в `crates/core/tests/`).
4. **Единая таблица IR:** при добавлении или изменении `Op` в `crates/core/src/ir.rs` необходимо синхронизировать `python/oxide_parse/ir_spec.py`, `decompile.py`, `expr.py` и заново сгенерировать `ir.schema.json` (`python scripts/gen_ir_schema.py`).
5. **Согласованность версий и заглушек (stubs):** версии должны совпадать в `pyproject.toml`, `crates/core/Cargo.toml`, `crates/py/Cargo.toml`, `Cargo.lock`, `python/oxide_parse/__init__.py` и `docs/architecture/publishing.md`. Каждая `#[pyfunction]` и метод PyO3 должны присутствовать в `python/oxide_parse/_core.pyi`.
6. **Тестируемая документация и паритет EN/RU:** поддерживайте длину `README.md` и `README.ru.md` в пределах `<= 280` строк каждый; примеры Python-кода в `README.md`, `README.ru.md`, `docs/guide/*.md` и `docs/ru/guide/*.md` выполняются тестом `tests/test_docs_examples.py`, там же выполняются doctest'ы модулей, проверки на отсутствие не-английского текста, проверки зеркальности EN/RU 1:1 и проверки двуязычных отчётов бенчмарков, а `llms.txt` / `llms-full.txt` генерируются скриптом `scripts/build_llms_txt.py`.
7. **Стандарт сообщений коммитов:** следуйте [`docs/ru/architecture/commit_standard.md`](docs/ru/architecture/commit_standard.md) (`<type>(<scope>): <summary>` плюс `Why:`, `Changes:`, `Verification:` и трейлеры `Refs:` / `Breaking-Change:`).

## Команды проверки

```bash
# Тесты Rust и сборки с изолированными фичами
cargo test -p oxide_parse-core --locked --features full
cargo check -p oxide_parse-core --locked --no-default-features --features engine-scraper
cargo check -p oxide_parse-core --locked --no-default-features --features engine-lite
cargo check -p oxide_parse-core --locked --no-default-features --features fast

# Сборка Python-расширения и запуск всех проверок
uv run maturin develop --release --features full
uv run pytest -q
uv run mypy
python scripts/gen_ir_schema.py --check
python scripts/build_llms_txt.py --check
```
