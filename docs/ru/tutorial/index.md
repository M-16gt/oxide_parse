# Главный учебник: Books to Scrape

Сквозной проект от первой карточки книги в HTML до готового скачиваемого парсера каталога по мотивам [Books to Scrape](https://books.toscrape.com/) и логики обхода из [учебника Scrapy](https://docs.scrapy.org/en/latest/intro/tutorial.html).

- **Минимальная версия:** `oxide-parse >= 9.1.5` (шаги 1–3 работают на `>= 9.1.4`; шаги 4–5 используют `on_error` в `follow`/`paginate` из `9.1.5`)
- **Внешние зависимости:** не требуются (только стандартная библиотека `urllib` для HTTP-режима)
- **Движки:** `stream` (`backend="auto"`) на шаге 1, `lite` (`backend="lite"`) на шагах 2–5

## План учебника

| Шаг | Тема | Ключевые примитивы | Страница |
|---|---|---|---|
| 1 | Первая страница каталога | `T.css`, `attr("title")`, `price()`, `url()` | [01_catalog_cards.md](01_catalog_cards.md) |
| 2 | Категория и пагинация в JSON | `paginate(..., max_pages=2)` | [02_category_pagination.md](02_category_pagination.md) |
| 3 | Страница книги и характеристики | `follow()`, `T.kv()`, соседний CSS `+` | [03_book_details.md](03_book_details.md) |
| 4 | Ошибки в реальных данных | `map(..., on_error="skip")`, `follow(..., on_error="null")` | [04_real_world_errors.md](04_real_world_errors.md) |
| 5 | Готовый скачиваемый парсер | Скрипт, IR-схема JSON, offline- и HTTP-запуск | [05_complete_parser.md](05_complete_parser.md) |

Все примеры выполняются оффлайн на сохранённых HTML-снимках из репозитория, поэтому проверка и сборка документации не зависят от доступности внешнего сайта.
