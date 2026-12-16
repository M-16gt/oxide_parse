# Рецепты 1–7: Карточки, таблицы и цены

## 1. Цитаты, авторы и теги

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Использует вложенный `.map()` для карточек и списков тегов, `.filter()` по списку тегов и `follow()` для обогащения записей со страницы биографии автора. Источник: [Scrapy Tutorial](https://docs.scrapy.org/en/latest/intro/tutorial.html).

```python
--8<-- "examples/recipes/r01_quotes.py"
```

```text
--8<-- "examples/recipes/r01_quotes.out"
```

## 2. Каталог с вариантами и миграция Crawl4AI

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Извлекает вложенные списки цветов, размеров и цен средствами `oxide_parse`, а также показывает детерминированный перенос CSS- и XPath-схем Crawl4AI через `migrate.from_crawl4ai`. Источник: [Crawl4AI — extraction without LLM](https://docs.crawl4ai.com/extraction/no-llm-strategies/).

```python
--8<-- "examples/recipes/r02_variants_crawl4ai.py"
```

```text
--8<-- "examples/recipes/r02_variants_crawl4ai.out"
```

## 3. Характеристики без стабильных классов

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Находит значения в таблице характеристик по текстовой подписи (`T.kv()`) и группирует плоскую разметку по тегу заголовка (`T.group_by()`).

```python
--8<-- "examples/recipes/r03_kv_and_groups.py"
```

```text
--8<-- "examples/recipes/r03_kv_and_groups.out"
```

## 4. Кривые таблицы

- **Движок:** `lite` / `scraper` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Корректно обрабатывает пропущенный `<tbody>`, изолирует вложенные таблицы от попадания ячеек во внешнюю сетку и разворачивает `rowspan`/`colspan` одинаково в `lite` и `scraper`. Источник: [html5lib tables01](../../../tests/fixtures/conformance/html5lib-tests/tree-construction/tables01.dat).

```python
--8<-- "examples/recipes/r04_broken_tables.py"
```

```text
--8<-- "examples/recipes/r04_broken_tables.out"
```

## 5. Текст с вложенными тегами

- **Движок:** `auto` (`stream`) | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Сравнивает `own_text()`, полный `.text()` и `.text(..., without=".badge, .sr-only")` в ситуациях, когда внутрь заголовка добавлены бейджи или скрытые метки. Источник: [Справочник Python API](../reference/python_api.md).

```python
--8<-- "examples/recipes/r05_nested_text.py"
```

```text
--8<-- "examples/recipes/r05_nested_text.out"
```

## 6. Цена в разных форматах

- **Движок:** `auto` (`stream`) | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Разбирает цены с пробелами и запятой (`1 299,50 €`), доллары (`$49.99`), бухгалтерские отрицательные значения (`($10.00)`) и тире (`49,- CHF`), изолируя нечисловые строки (`"Contact sales"`) через `on_error="skip"`.

```python
--8<-- "examples/recipes/r06_price_formats.py"
```

```text
--8<-- "examples/recipes/r06_price_formats.out"
```

## 7. Адаптивные изображения (`srcset`)

- **Движок:** `auto` (`stream`) | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Разбирает кандидаты `srcset` по WHATWG, отбрасывает некорректные дескрипторы (`0w`) и дубли ширины, выбирает `"max"` или `min_width` и разрешает ссылки через `<base href>`. Источник: [MDN — Responsive images](https://developer.mozilla.org/en-US/docs/Web/HTML/Guides/Responsive_images).

```python
--8<-- "examples/recipes/r07_responsive_srcset.py"
```

```text
--8<-- "examples/recipes/r07_responsive_srcset.out"
```
