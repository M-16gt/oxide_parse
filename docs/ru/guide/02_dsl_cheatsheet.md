# Шпаргалка по DSL (`T`)

Всё, что можно написать в схеме на одной странице. Полные сигнатуры находятся в [reference/python_api.md](../reference/python_api.md).

```python
from oxide_parse import T, compile, follow, paginate, if_, coalesce
```

## Чтение конвейеров

`T` представляет текущий узел или значение. `T.css(".card").css("h2").text()` читается слева направо: найти карточки, найти заголовки внутри них, прочитать текст. До вызова `compile()` цепочка `T` только записывает операции, не касаясь ни одного документа.

Четыре базовых правила:

- `.text()`, `.attr()` и `.html()` на списке узлов читают **первый** узел. Чтобы собрать все совпадения, используйте `.map(...)`.
- Если шаг ничего не находит, `None` проходит дальше по конвейеру без исключений. `.default(x)` задаёт запасное значение; `.required()` превращает `None` в ошибку.
- Аргументы для `default`, `if_`, `coalesce`, `eq` и т. д. вычисляются относительно **текущего контекста** (карточки внутри `map`), а не относительно значения слева.
- Никогда не используйте операторы Python `and`/`or`/`not`/`if` внутри схем (`bool(expr)` выбрасывает `TypeError`). Используйте `&`, `|`, `~` и `if_()`.

## Навигация

| Задача | Выражение |
|---|---|
| Все совпадения CSS | `T.css("a.item")` |
| XPath 1.0 | `T.xpath("//h1")` (только DOM-движки) |
| Первый / последний элемент | `.first()`, `.last()` |
| По индексу | `T.css("li")[0]`, `.at(1)` (или `.last()` для последнего) |
| Срезы | `T[1:]`, `T[:5]`, `.slice(1, 4)`, `.rest()` (всё после первого) |
| Обход дерева | `.parent()`, `.children()`, `.root()` |
| Ключ JSON | `T["props"]["items"]`, `.key("props")` |
| Прямые потомки карточки | `T.css(":scope > .title")` |

```python
html = "<ul><li>1</li><li>2</li><li>3</li><li>4</li></ul>"
schema = {
    "middle": T.css("li").slice(1, 3).map(T.text()),
    "last": T.css("li")[-1:].map(T.text()),
}
print(compile(schema, backend="auto").extract(html))
```

```text
{'middle': ['2', '3'], 'last': ['4']}
```

## Извлечение

| Задача | Выражение |
|---|---|
| Текст | `.text()` (потомки `<script>`/`<style>` пропускаются автоматически) |
| Объединённый и обрезанный текст | `.text(" ", strip=True)` |
| Исключение поддеревьев | `.text(" ", strip=True, without=".ad, .share")` |
| `<br>` как перенос строки | `.text(" ", strip=True, br="\n")` |
| Атрибут | `.attr("href")` |
| Наличие атрибута | `.has_attr("disabled")` (обрабатывает флаги без значения вроде `<button disabled>`) |
| HTML | `.html()`, `.inner_html()` |
| Markdown | `.markdown(without=".ad")` (DOM-движки) |
| Скелет под размер промпта | `.distill(max_chars=8000)` |
| Индекс элемента в `map` | `T.index()` |
| Количество / наличие | `.count()`, `.exists()` |
| Значение метаданных | `T.meta("title")` |

```python
html = '<div class="d">Screen: OLED<br>Refresh: 120 Hz<span class="ad">promo</span></div>'
schema = {"spec": T.css(".d").text(" ", strip=True, br="\n", without=".ad")}
print(compile(schema, backend="auto").extract(html))
```

```text
{'spec': 'Screen: OLED\nRefresh: 120 Hz'}
```

## Строки и типы

| Задача | Выражение |
|---|---|
| Обрезка и регистр | `.strip()`, `.lower()`, `.upper()` |
| Замена | `.replace("old", "new")` |
| Разбиение / склейка | `.split(",")`, `.join(", ")` |
| Регулярные выражения | `.regex(r"(\d+)", 1)`, `.regex_all(r"\d+")` |
| Числа | `.int()`, `.float()` |
| Булевы значения | `.bool()` |
| Разрешение относительного URL | `.url()` или `.url("https://base/")` |

`.int()` и `.float()` поддерживают символы валют и локальные разделители из коробки: `"$1,299.50"` -> `1299.5`, `"19,99 €"` -> `19.99`, `"12 990 ₽"` -> `12990`, `"1.299,50"` -> `1299.5`. Одиночная запятая с тремя цифрами после неё (`1,299`) считается разделителем тысяч, если целая часть не `0` и не длиннее трёх цифр, а `"Model-3"` не читается как `-3`. Если в тексте нет числа, преобразование выбрасывает ошибку извлечения вместо возврата `None`.

## Null-значения и значения по умолчанию

| Задача | Выражение |
|---|---|
| Значение по умолчанию | `.default("—")` |
| Обязательное значение | `.required()` |
| Считать пустые строки отсутствующими | `.non_empty().default("—")` |
| Первая непустая альтернатива | `coalesce(T.attr("title"), T.text())` |

```python
html = "<p></p>"
schema = {
    "price": T.css(".price").text().float(),
    "label": T.css(".label").text().default("—"),
}
print(compile(schema).extract(html))
```

```text
{'price': None, 'label': '—'}
```

## Коллекции и логика

| Задача | Выражение |
|---|---|
| Преобразование элементов | `.map({...})`, `.map(T.text())` |
| Карантин битых записей | `.map({...}, on_error="skip")` или `"null"` |
| Выравнивание вложенных списков | `.flat_map(...)` |
| Фильтрация | `.filter(T.attr("data-on") == "1")` |
| Сравнения | `==`, `!=`, `.contains()`, `.startswith()`, `.endswith()` |
| Логические операции | `&`, `\|`, `~` |
| Условие | `if_(cond, then, otherwise)` |

```python
html = '''<ul>
  <li data-on="1" data-hot>A</li>
  <li data-on="0">B</li>
  <li data-on="1" title="Featured">C</li>
</ul>'''
schema = {
    "items": T.css("li").filter(T.attr("data-on") == "1").map({
        "name": T.text(),
        "hot": if_(T.has_attr("data-hot"), "yes", "no"),
        "label": coalesce(T.attr("title"), T.text()),
    }),
}
print(compile(schema).extract(html))
```

```text
{'items': [{'name': 'A', 'hot': 'yes', 'label': 'A'}, {'name': 'C', 'hot': 'no', 'label': 'Featured'}]}
```

## Плоская разметка

Страницы часто выкладывают секции последовательно внутри одного контейнера: заголовок, несколько абзацев, ещё один заголовок. Если у секций нет обёрточных элементов, используйте `group_by`:

```python
html = '''<div class="specs">
  <h3>Display</h3><p>14"</p><p>OLED</p>
  <h3>Memory</h3><p>32 GB</p>
</div>'''
schema = {
    "specs": T.css(".specs").group_by("h3").map({
        "section": T.first().text(),
        "items": T.rest().map(T.text()),
    }),
}
print(compile(schema, backend="auto").extract(html))
```

```text
{'specs': [{'section': 'Display', 'items': ['14"', 'OLED']}, {'section': 'Memory', 'items': ['32 GB']}]}
```

Внутри `group_by(...).map(...)` текущим списком узлов является сама группа: `T.first()` — это заголовок, а `T.rest()` содержит всё после него. Если нужны только пары `{"header": ..., "items": [...]}`, выражение `T.css(".specs").sections("h3", items="p")` ещё короче.

Для таблиц «метка/значение» `T.kv("Weight")` находит `th`/`dt`/`td`/`label`/`strong`/`b`/`span`/`div`, совпадающий с этой меткой, и возвращает следующий соседний элемент:

```python
html = "<table><tr><th>Weight</th><td>1.1 kg</td></tr></table>"
print(compile({"weight": T.kv("Weight").text().float()}).extract(html))
```

```text
{'weight': 1.1}
```

## Гибридные данные и подзапросы

Подробнее — в отдельных руководствах:

| Паттерн | Выражение | Руководство |
|---|---|---|
| JSON внутри `<script>` | `T.css("script#__NEXT_DATA__").text().parse_json()["props"]` | [04](04_hybrid_html_json.md) |
| JSON в переменной JS | `.js_json("window.__STATE__")["cart"]` | [04](04_hybrid_html_json.md) |
| JSON-LD | `T.json_ld("Product")[0]["name"]` | [04](04_hybrid_html_json.md) |
| OpenGraph / Twitter | `T.meta_tags()`, `T.meta_tags(values="first")["og:image"]` | [04](04_hybrid_html_json.md) |
| Самовосстанавливающийся селектор | `T.css(".price", adaptive="price")` | [05](05_adaptive_and_repair.md) |
| Подзапрос к связанной странице | `follow(request=..., schema=..., meta=...)` | [06](06_follow_and_crawling.md) |
| Пагинация по кнопке `next` | `paginate(items=..., next=..., max_pages=..., max_items=...)` | [06](06_follow_and_crawling.md) |
