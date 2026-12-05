# Документация `oxide_parse`

[English](../index.md) | Русский

Структурирована по задачам: руководства с запускаемыми примерами, готовые промпты для LLM, краткие справочники и устройство ядра.

## С чего начать

- **Впервые в библиотеке:** [guide/01_quickstart.md](guide/01_quickstart.md) (пять минут от установки до рабочего парсера).
- **Поиск метода `T`:** [guide/02_dsl_cheatsheet.md](guide/02_dsl_cheatsheet.md).
- **Генерация или миграция схем с помощью LLM:** [ai/prompt_generate_schema.md](ai/prompt_generate_schema.md) и [ai/prompt_migrate.md](ai/prompt_migrate.md).
- **Точные сигнатуры, формат IR и функции XPath:** [reference/python_api.md](reference/python_api.md).

## Карта документации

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
| [ir_spec.md](reference/ir_spec.md) | Спецификация JSON/YAML IR, `validate_ir()` и [ir.schema.json](../../python/oxide_parse/ir.schema.json) |
| [selectors_and_xpath.md](reference/selectors_and_xpath.md) | Матрица CSS-селекторов по движкам и спецификация XPath 1.0 |
| [cli.md](reference/cli.md) | CLI `oxide-parse`: `distill`, `markdown`, `run`, `validate`, `decompile`, `migrate`, `prompt` |

### Внутреннее устройство и история (`architecture/`, `archive/`)

| Файл | Содержание |
|---|---|
| [architecture/overview.md](architecture/overview.md) | Слои ядра: Tokenizer -> Events -> Arena/Stream -> Executor -> PyO3 |
| [architecture/conformance.md](architecture/conformance.md) | Наборы тестов совместимости: html5lib, cascadia, Sizzle, libxml2 |
| [architecture/benchmarks.md](architecture/benchmarks.md) | Методология бенчмарков и анализ узких мест |
| [architecture/publishing.md](architecture/publishing.md) | Кроссплатформенная сборка wheel-пакетов и публикация на PyPI |
| [architecture/commit_standard.md](architecture/commit_standard.md) | Структура сообщений коммитов, типы, области и правила блока проверки |
| [CHANGELOG.ru.md](../../CHANGELOG.ru.md) | История релизов |
| [archive/audit_v7_v8.md](archive/audit_v7_v8.md) | Архивные заметки аудита v7–v8 |
| [archive/roadmap_v7_v8.md](archive/roadmap_v7_v8.md) | Архивные заметки дорожной карты v7–v9 |

### Индексы для LLM

- [llms.txt](../../llms.txt) — компактный индекс `<= 4 KiB` в формате llmstxt.org.
- [llms-full.txt](../../llms-full.txt) — объединённый пакет контекста (`README.md`, шпаргалка по DSL, спецификация IR, промпты).

## Запускаемые примеры в документации

Примеры на Python в `README.md` и `docs/guide/*.md` выполняются через `pytest` с помощью [test_docs_examples.py](../../tests/test_docs_examples.py):
- каждый блок ```` ```python ```` без `# skip-doctest` выполняется по порядку в пространстве имён файла;
- если сразу за блоком Python следует блок ```` ```text ````, его стандартный вывод должен совпадать с ним построчно.
