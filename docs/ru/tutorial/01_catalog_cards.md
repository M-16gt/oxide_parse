# Шаг 1: Карточки первой страницы каталога

На сайте [Books to Scrape](https://books.toscrape.com/) каждая карточка книги обёрнута в `<article class="product_pod">`.

## Где смотреть исходный HTML

Откройте DevTools (`Просмотреть код`) на карточке книги:
- Видимый текст ссылки в `<h3><a>` у длинных названий обрезан (`"A Light in the ..."`).
- Полное название без усечения хранится в **атрибуте `title`** (`title="A Light in the Attic"`).
- Цена находится в `<p class="price_color">£51.77</p>`, а статус наличия — в `<p class="instock availability">In stock</p>`.
- Рейтинг (`One` .. `Five`) записан вторым классом на `<p class="star-rating Three">`.

Использование `.attr("title")` вместо `.text()` защищает от обрезки длинных названий, а передача `meta={"base_url": ...}` позволяет `.url()` автоматически преобразовывать относительные ссылки карточек в абсолютные.

## Схема и вывод (`backend="auto"` -> `stream`)

```python
--8<-- "examples/books_to_scrape/step1_cards.py"
```

```text
--8<-- "examples/books_to_scrape/step1_cards.out"
```

**Далее:** [Шаг 2 — Категория и пагинация](02_category_pagination.md).
