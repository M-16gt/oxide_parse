# Каталог практических рецептов

Поиск по симптому или прикладной задаче. Для каждого рецепта указаны **Движок**, **Минимальная версия** (`9.1.4` или `9.1.5`), **Внешние зависимости** и **Транспорт**. Все примеры проверяются оффлайн в CI на сохранённых данных.

## Поиск по задаче

| Задача / Симптом | Перейти к рецепту | Движок | Транспорт |
|---|---|---|---|
| **Пропавшая цена / частичная ошибка** (`on_error="skip"`) | [6. Цена в разных форматах](01_cards_tables_and_prices.md#6-цена-в-разных-форматах) | `auto` (`stream`) | Оффлайн / HTTP |
| **Сломанная таблица** (`rowspan`, вложенные таблицы) | [4. Кривые таблицы](01_cards_tables_and_prices.md#4-кривые-таблицы) | `lite` / `scraper` | Оффлайн / HTTP |
| **JSON внутри HTML** (`__NEXT_DATA__`, Flight) | [9. Состояние приложения в HTML](02_json_apis_and_xml.md#9-состояние-приложения-внутри-html) | `lite` | Оффлайн / HTTP |
| **Данные после клика / бесконечная лента** | [15. «Показать ещё» и бесконечная лента](03_javascript_and_browser.md#15-кнопка-показать-ещё-и-бесконечная-лента) | `lite` | Браузер (`playwright` / `crawlee`) |
| **Сайт поменял разметку** | [18. Адаптивные селекторы](04_rag_adaptive_pdf_and_resilience.md#18-сайт-поменял-разметку-adaptive) | `lite` | Оффлайн / HTTP |
| **PDF с текстом и скан с OCR** | [19. Текстовый PDF и скан OCR](04_rag_adaptive_pdf_and_resilience.md#19-pdf-с-текстом-и-pdf-скан) | Python-хэлпер | Локально / OCR-коллбэк |

## Все 20 рецептов

### Карточки, таблицы и цены ([01_cards_tables_and_prices.md](01_cards_tables_and_prices.md))

| # | Рецепт | Движок | Мин. версия | Внешние зависимости |
|---|---|---|---|---|
| 1 | [Цитаты, авторы и теги](01_cards_tables_and_prices.md#1-цитаты-авторы-и-теги) | `lite` | `9.1.4` | Нет (HTTP-клиент опционально) |
| 2 | [Варианты товара и миграция Crawl4AI](01_cards_tables_and_prices.md#2-каталог-с-вариантами-и-миграция-crawl4ai) | `lite` | `9.1.4` | Нет |
| 3 | [Характеристики без классов (`kv`, `group_by`)](01_cards_tables_and_prices.md#3-характеристики-без-стабильных-классов) | `lite` | `9.1.4` | Нет |
| 4 | [Кривые таблицы](01_cards_tables_and_prices.md#4-кривые-таблицы) | `lite` / `scraper` | `9.1.4` | Нет |
| 5 | [Текст с вложенными тегами](01_cards_tables_and_prices.md#5-текст-с-вложенными-тегами) | `auto` (`stream`) | `9.1.4` | Нет |
| 6 | [Цена в разных форматах](01_cards_tables_and_prices.md#6-цена-в-разных-форматах) | `auto` (`stream`) | `9.1.5` | Нет |
| 7 | [Адаптивные изображения (`srcset` + `<base>`)](01_cards_tables_and_prices.md#7-адаптивные-изображения-srcset) | `auto` (`stream`) | `9.1.5` | Нет |

### Структурированные данные, JSON API и XML ([02_json_apis_and_xml.md](02_json_apis_and_xml.md))

| # | Рецепт | Движок | Мин. версия | Внешние зависимости |
|---|---|---|---|---|
| 8 | [Данные товара в JSON-LD и приоритеты](02_json_apis_and_xml.md#8-данные-товара-в-json-ld-и-приоритеты) | `lite` | `9.1.4` | Нет |
| 9 | [Состояние приложения внутри HTML](02_json_apis_and_xml.md#9-состояние-приложения-внутри-html) | `lite` | `9.1.5` | Нет |
| 10 | [Поиск книг через Open Library JSON API](02_json_apis_and_xml.md#10-поиск-книг-через-json-api) | `json` | `9.1.4` | Нет (HTTP-клиент опционально) |
| 11 | [Пагинация REST `Link` и GraphQL `endCursor`](02_json_apis_and_xml.md#11-два-вида-api-пагинации-rest-и-graphql) | `json` | `9.1.4` | Нет (HTTP-клиент опционально) |
| 12 | [HTML-фрагмент `<td>` внутри JSON](02_json_apis_and_xml.md#12-html-фрагмент-внутри-json) | `json` | `9.1.5` | Нет |
| 13 | [XML Sitemap и ленты RSS/Atom](02_json_apis_and_xml.md#13-xml-sitemap-и-ленты-rss) | `xml` | `9.1.4` | Нет |

### JavaScript и браузер ([03_javascript_and_browser.md](03_javascript_and_browser.md))

| # | Рецепт | Движок | Мин. версия | Внешние зависимости |
|---|---|---|---|---|
| 14 | [Данные появляются после JavaScript](03_javascript_and_browser.md#14-данные-появляются-после-javascript) | `json` / `auto` | `9.1.4` | API (Нет) / Браузер (`playwright`) |
| 15 | [«Показать ещё» и бесконечная лента](03_javascript_and_browser.md#15-кнопка-показать-ещё-и-бесконечная-лента) | `lite` | `9.1.4` | `playwright` / `crawlee` |
| 16 | [`iframe` и открытый Shadow DOM](03_javascript_and_browser.md#16-iframe-и-открытый-shadow-dom) | `lite` | `9.1.4` | `playwright` для фреймов / shadow roots |

### RAG, Adaptive, PDF и отказоустойчивый обход ([04_rag_adaptive_pdf_and_resilience.md](04_rag_adaptive_pdf_and_resilience.md))

| # | Рецепт | Движок | Мин. версия | Внешние зависимости |
|---|---|---|---|---|
| 17 | [Статья для RAG в Markdown](04_rag_adaptive_pdf_and_resilience.md#17-статья-для-rag-в-markdown) | `lite` | `9.1.4` | Нет |
| 18 | [Сайт поменял разметку (`adaptive`)](04_rag_adaptive_pdf_and_resilience.md#18-сайт-поменял-разметку-adaptive) | `lite` | `9.1.4` | Нет (LLM опционально через `repair`) |
| 19 | [PDF с текстом и PDF-скан с OCR](04_rag_adaptive_pdf_and_resilience.md#19-pdf-с-текстом-и-pdf-скан) | Python-хэлпер | `9.1.5` | Нет (OCR-движок опционально) |
| 20 | [Обход с частичными сбоями](04_rag_adaptive_pdf_and_resilience.md#20-обход-с-частичными-сбоями) | `lite` | `9.1.5` | Нет (HTTP-клиент опционально) |
