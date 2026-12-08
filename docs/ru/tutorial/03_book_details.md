# Шаг 3: Страница книги и характеристики

На [странице книги](https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html) находятся данные, которых нет в общей сетке каталога: `UPC`, полное описание и точный остаток на складе.

Вместо хрупких индексов строк вроде `tr:nth-child(4)` выбирайте значения из таблицы характеристик по текстовой подписи с помощью `T.kv("UPC")` и `T.kv("Availability")`. Внутри `T.kv()` компилируется в XPath по подписи (`th`/`dt`/`td` -> `following-sibling::*[1]`), поэтому порядок строк не ломает схему.

Вставьте `follow(T.css("h3 a").attr("href").url(), detail_schema)` внутрь `card_schema`, чтобы `oxide_parse` запрашивал все страницы книг через ваш коллбэк `fetch`.

## Схема и вывод (`backend="lite"`)

```python
--8<-- "examples/books_to_scrape/step3_details.py"
```

```text
--8<-- "examples/books_to_scrape/step3_details.out"
```

**Далее:** [Шаг 4 — Ошибки в реальных данных](04_real_world_errors.md).
