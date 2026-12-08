# Документация `oxide_parse`

[English](../index.md) | Русский

Декларативный компилятор извлечения данных: опишите схему через `T`, инспектируйте её как JSON IR и выполняйте в потоковом (`stream`) или DOM-режиме (`lite`, `scraper`, `xml`) на Rust. Сайт документации: [m-16gt.github.io/oxide_parse/ru/](https://m-16gt.github.io/oxide_parse/ru/).

## Входной HTML, схема `T`, результат

```python
--8<-- "examples/home/demo.py"
```

```text
--8<-- "examples/home/demo.out"
```

## Три точки входа

| Цель | Перейти | Что внутри |
|---|---|---|
| **Начать с нуля** | [Учебник Books to Scrape](tutorial/index.md) | 5 последовательных шагов от первой карточки книги до готового offline/HTTP-парсера |
| **Найти пример** | [Каталог рецептов (20 задач)](recipes/index.md) | Поиск по задаче («пропавшая цена», «сломанная таблица», «JSON внутри HTML», «данные после клика») с указанием движка и зависимостей |
| **Справочник API** | [Python API](reference/python_api.md) · [Границы](reference/boundaries.md) | Сигнатуры, JSON Schema IR, CLI, матрица CSS/XPath, границы HTTP и браузера |

## Карта документации

### Учебник (`tutorial/`)

| Файл | Содержание |
|---|---|
| [tutorial/index.md](tutorial/index.md) | План сквозного проекта Books to Scrape, установка, офлайн и HTTP-режимы |
| [01_catalog_cards.md](tutorial/01_catalog_cards.md) | Разбор карточек каталога, атрибут `title` против усечённого текста, цены с валютой |
| [02_category_pagination.md](tutorial/02_category_pagination.md) | Обход категории через `paginate(..., max_pages=2)` и сохранение в JSON |
| [03_book_details.md](tutorial/03_book_details.md) | Переход на страницу книги через `follow()` и чтение таблицы характеристик через `T.kv()` |
| [04_real_world_errors.md](tutorial/04_real_world_errors.md) | Битые цены и недоступные страницы: `on_error="skip"` / `"null"` и `det.errors` |
| [05_complete_parser.md](tutorial/05_complete_parser.md) | Готовый скачиваемый парсер, JSON-схема IR и ожидаемый JSON |

### Практические рецепты (`recipes/`)

| Файл | Содержание |
|---|---|
| [recipes/index.md](recipes/index.md) | Поиск по симптому/задаче, матрица HTTP vs браузер и оглавление всех 20 рецептов |
| [01_cards_tables_and_prices.md](recipes/01_cards_tables_and_prices.md) | Цитаты, варианты товара и Crawl4AI, `kv`/`group_by`, кривые таблицы, текст, цены, `srcset` |
| [02_json_apis_and_xml.md](recipes/02_json_apis_and_xml.md) | JSON-LD `@id`, `__NEXT_DATA__`/Flight, Open Library API, REST/GraphQL, `parse_html`, Sitemap/RSS |
| [03_javascript_and_browser.md](recipes/03_javascript_and_browser.md) | Обход через JS API и HTML браузера, «Показать ещё» / скролл, `iframe` и открытый Shadow DOM |
| [04_rag_adaptive_pdf_and_resilience.md](recipes/04_rag_adaptive_pdf_and_resilience.md) | RAG Markdown, `adaptive` после редизайна, бинарный PDF + OCR-коллбэк, частичные сбои обхода |

### Руководства (`guide/`)

| Файл | Содержание |
|---|---|
| [01_quickstart.md](guide/01_quickstart.md) | Установка, первая схема, компиляция `Plan`, `on_error`, сериализация JSON/Python |
| [02_dsl_cheatsheet.md](guide/02_dsl_cheatsheet.md) | Шпаргалка по `T`: навигация, типы, null-безопасность, фильтры, `group_by`, `kv` |
| [03_choosing_engine.md](guide/03_choosing_engine.md) | `stream` vs `lite` vs `scraper` vs `json` vs `auto`, чтение `plan.explain()` |
| [04_hybrid_html_json.md](guide/04_hybrid_html_json.md) | `__NEXT_DATA__`, `window.__STATE__`, JSON-LD и `<meta>` в одной схеме |
| [05_adaptive_and_repair.md](guide/05_adaptive_and_repair.md) | Адаптивные селекторы, хранилища отпечатков, LLM-восстановление, `to_python()` |
| [06_follow_and_crawling.md](guide/06_follow_and_crawling.md) | `follow`, `paginate`, sync/async-драйверы, цикл `Session`, `extract_batch` |
| [07_llm_rag_markdown.md](guide/07_llm_rag_markdown.md) | `distill()`, `markdown()` для RAG, миграция из Crawl4AI и карт селекторов |

### AI-промпты и экосистема (`ai/`)

| Файл | Содержание |
|---|---|
| [prompt_generate_schema.md](ai/prompt_generate_schema.md) | Системный промпт: HTML / `distill()` в схему `oxide_parse` |
| [prompt_migrate.md](ai/prompt_migrate.md) | Миграция с Crawl4AI, Scrapy/Parsel, BS4, Selectolax, Scrapling |
| [prompt_self_healing.md](ai/prompt_self_healing.md) | Системный промпт и формат пакетного запроса для коллбэков `repair` / `repair_batch` |

### Справочник (`reference/`)

| Файл | Содержание |
|---|---|
| [python_api.md](reference/python_api.md) | Методы `T`, `Plan`, `Session`, `Detailed`, `RepairResult`, `migrate`, `prompts` |
| [boundaries.md](reference/boundaries.md) | Разделение ответственности: извлечение, HTTP-транспорт и браузер |
| [ir_spec.md](reference/ir_spec.md) | Спецификация JSON/YAML IR, `validate_ir()` и [ir.schema.json](../../python/oxide_parse/ir.schema.json) |
| [selectors_and_xpath.md](reference/selectors_and_xpath.md) | Матрица CSS-селекторов по движкам и спецификация XPath 1.0 |
| [cli.md](reference/cli.md) | CLI `oxide-parse`: `distill`, `markdown`, `run`, `validate`, `decompile`, `migrate`, `prompt` |

### Внутреннее устройство и история (`architecture/`, `archive/`)

| Файл | Содержание |
|---|---|
| [architecture/overview.md](architecture/overview.md) | Слои ядра: Tokenizer -> Events -> Arena/Stream -> Executor -> PyO3 |
| [architecture/conformance.md](architecture/conformance.md) | Наборы тестов совместимости: html5lib, cascadia, Sizzle, libxml2 |
| [architecture/benchmarks.md](architecture/benchmarks.md) | Методология бенчмарков и анализ узких мест |
| [architecture/publishing.md](architecture/publishing.md) | Кроссплатформенная сборка wheel-пакетов, публикация на PyPI и GitHub Pages |
| [architecture/commit_standard.md](architecture/commit_standard.md) | Структура сообщений коммитов, типы, области и правила блока проверки |
| [CHANGELOG.ru.md](../../CHANGELOG.ru.md) | История релизов |
| [archive/audit_v7_v8.md](archive/audit_v7_v8.md) | Архивные заметки аудита v7–v8 |
| [archive/roadmap_v7_v8.md](archive/roadmap_v7_v8.md) | Архивные заметки дорожной карты v7–v9 |

### Индексы для LLM

- [llms.txt](../../llms.txt) — компактный индекс `<= 4 KiB` в формате llmstxt.org.
- [llms-full.txt](../../llms-full.txt) — объединённый пакет контекста (`README.md`, шпаргалка по DSL, спецификация IR, промпты).

## Запускаемые примеры в документации

Примеры на Python в `README.md`, `docs/index.md`, `docs/tutorial/*.md`, `docs/recipes/*.md`, `docs/reference/boundaries.md` и `docs/guide/*.md` выполняются через `pytest` с помощью [test_docs_examples.py](../../tests/test_docs_examples.py):
- каждый блок ```` ```python ```` без `# skip-doctest` выполняется по порядку в пространстве имён файла;
- если сразу за блоком Python следует блок ```` ```text ````, его стандартный вывод должен совпадать с ним построчно.
