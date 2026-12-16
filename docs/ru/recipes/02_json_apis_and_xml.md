# Рецепты 8–13: Структурированные данные, JSON API и XML

## 8. Данные товара в JSON-LD и приоритеты

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Разворачивает JSON-LD `@graph`, разрешает ссылки `@id` (`resolve_refs=True`) и задаёт приоритет JSON-LD -> Microdata -> HTML через `coalesce()`. Источник: [Google — Product structured data](https://developers.google.com/search/docs/appearance/structured-data/product-snippet).

```python
--8<-- "examples/recipes/r08_json_ld_priority.py"
```

```text
--8<-- "examples/recipes/r08_json_ld_priority.out"
```

## 9. Состояние приложения внутри HTML

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Показывает три раздельных способа достать состояние SPA из HTML: `__NEXT_DATA__` (`parse_json()`), присваивание в `<script>` (`js_json()`) и чанки Next.js App Router Flight (`next_flight()`). Источник: [Next.js — getServerSideProps](https://nextjs.org/docs/pages/building-your-application/data-fetching/get-server-side-props).

```python
--8<-- "examples/recipes/r09_app_state_html.py"
```

```text
--8<-- "examples/recipes/r09_app_state_html.out"
```

## 10. Поиск книг через JSON API

- **Движок:** `json` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Читает выдачу Open Library (`docs`, `author_name`, вложенные `editions.docs`), подставляет `.default()` при отсутствии вложенных полей и ограничивает обход через `max_pages=2`. Источник: [Open Library Search API](https://openlibrary.org/dev/docs/api/search).

```python
--8<-- "examples/recipes/r10_openlibrary_json_api.py"
```

```text
--8<-- "examples/recipes/r10_openlibrary_json_api.out"
```

## 11. Два вида API-пагинации: REST и GraphQL

- **Движок:** `json` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Показывает REST-заголовок `Link: <...>; rel="next"` (`T.meta("headers")["link"].link_header("next")`) и курсорную GraphQL-пагинацию, возвращающую словарь следующего запроса с `endCursor`. Источники: [GitHub REST pagination](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api) · [GraphQL Pagination](https://graphql.org/learn/pagination/).

```python
--8<-- "examples/recipes/r11_api_pagination_rest_graphql.py"
```

```text
--8<-- "examples/recipes/r11_api_pagination_rest_graphql.out"
```

## 12. HTML-фрагмент внутри JSON

- **Движок:** `json` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Когда API возвращает ячейки `<td>...</td>` внутри JSON-строки, передайте `fragment="tr"` в `parse_html()`, чтобы парсер HTML5 разобрал строку в контексте табличной строки вместо отбрасывания тегов `<td>`.

```python
--8<-- "examples/recipes/r12_html_fragment_in_json.py"
```

```text
--8<-- "examples/recipes/r12_html_fragment_in_json.out"
```

## 13. XML Sitemap и ленты RSS

- **Движок:** `xml` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Обходит индекс карт сайта -> `<urlset>` через `follow(..., format="xml")` и разбирает RSS-ленты с пространствами имён и CDATA HTML в `content:encoded`. Источник: [Протокол Sitemap](https://sitemaps.org/protocol.html).

```python
--8<-- "examples/recipes/r13_xml_sitemap_rss.py"
```

```text
--8<-- "examples/recipes/r13_xml_sitemap_rss.out"
```
