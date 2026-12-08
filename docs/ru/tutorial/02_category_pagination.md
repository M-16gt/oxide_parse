# Шаг 2: Категория и пагинация

Страницы категории ссылаются на следующую страницу через `<li class="next"><a href="page-2.html">next</a></li>`.

Оберните `T.css(".product_pod").map(card_schema)` в `paginate(..., T.css("li.next a").attr("href").url(), max_pages=2)`. Параметр `max_pages=2` ограничивает обход двумя страницами категории и страхует при отладке.

## Схема и вывод (`backend="lite"`)

```python
--8<-- "examples/books_to_scrape/step2_pagination.py"
```

```text
--8<-- "examples/books_to_scrape/step2_pagination.out"
```

**Далее:** [Шаг 3 — Страница книги](03_book_details.md).
