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

## Вычисления по извлечённым данным

Чтобы посчитать сумму со скидкой, передайте `math:eval(...)` в `xpath()`. Rust компилирует формулу один раз при создании плана. Она работает с извлечёнными значениями на всех движках, включая JSON и stream. План хранит формулу в прежнем формате строки XPath.

```python
html = '<li data-qty="3">$10</li><li data-qty="2">$5</li>'
rows = T.css("li").map({"price": T.text().float(), "qty": T.attr("data-qty").int()})
amounts = rows.map(T.xpath("math:eval(price * qty * 0.8)"))
plan = compile({"total": amounts.xpath("math:eval(sum(.))")}, backend="stream")
print(plan.extract(html))  # {'total': 32.0}
```

Точка `.` обозначает текущее значение, имя поля пишется без кавычек. Текст сначала преобразуйте в число через `.int()` или `.float()`.

- Числа имеют тип `f64`. Доступны операции `+`, `-`, `*`, `div`, `mod`. Ставьте пробелы при вычитании, как в `a - b`, поскольку `a-b` обозначает имя поля.
- Доступны функции `abs`, `sqrt`, `pow(x, y)`, `round`, `floor` и `ceiling`. Для списка передайте имя поля или `.` в `sum`, `min`, `max`, `mean`, `stddev` (стандартное отклонение генеральной совокупности) или `count` (число всех элементов).
- Если значение отсутствует, операнд нечисловой, делитель равен нулю или результат не конечен, формула возвращает `None`. Можно применить `.default()` или `.required()`. Для пустого списка только `sum` и `count` возвращают ноль.
- Ограничения на всё выражение составляют 4096 байт и 128 токенов. Ошибки синтаксиса и неизвестные функции выявляются при компиляции.

### Выбор элемента по числовому ключу

`min_by(key)` и `max_by(key)` за один проход возвращают исходный элемент. Они пропускают ключи со значением `None` и сохраняют первое лучшее совпадение. Если лучший результат разделили несколько элементов, при `unique=True` вернётся `None`. Для пустой коллекции или отсутствия всех ключей результат тоже `None`.

```python
html = '<h1>12</h1><li data-price="8">A</li><li data-price="13">B</li>'
target = T.root().css_one("h1").text().int()
distance = (target - T.attr("data-price").int()) ** 2
nearest = T.css("li").min_by(distance, unique=True).text()
assert compile(nearest, backend="lite").extract(html) == "B"
```

`css_one(s)` означает `css(s).one()` и требует ровно одного совпадения. Чтение целевой цены от корня, как в примере, кэшируется в пределах документа. Цена кандидата вычисляется для каждого элемента. В `stream` применяйте `min_by` или `max_by` к записям, уже извлечённым через `map`.

`.len()` считает символы Unicode, элементы списка или ключи объекта. Операции `.len()`, `+`, `-`, `*`, `/`, `**`, унарный минус и `.abs()` сохраняют `None`. Для числовых ключей и арифметики используются конечные числа `f64`. Сначала преобразуйте текст в число. Неверный тип и неконечный результат арифметики вызывают ошибку извлечения с путём поля.

## Свои алгоритмы на Rust

`rust:call('имя')` передаёт текущее значение функции на Rust. Встроенный алгоритм `weighted_stats_v1` принимает список записей с числовым значением `value` и неотрицательным весом `weight`. Результат содержит взвешенное среднее `mean`, стандартное отклонение генеральной совокупности `stddev` и сумму весов `weight`. Некорректная запись или нулевая сумма весов дают `None`.

```python
from oxide_parse import Plan, T, compile

stats = T["rows"].xpath("rust:call('weighted_stats_v1')")
plan = compile({"average": stats["mean"]}, backend="json")
saved = plan.dumps("json")
restored = Plan.loads(saved, "json", backend="json")
data = {"rows": [{"value": 1, "weight": 1}, {"value": 3, "weight": 3}]}
assert restored.extract(data) == {"average": 2.5}
```

Для собственных алгоритмов создайте отдельную папку с доверенными исходниками. Каждый файл `.rs` в корне этой папки определяет одну функцию `pub(super) fn run(input: &crate::Value) -> crate::Value`. Имя файла без расширения становится именем алгоритма в плане с учётом регистра. Используйте от 1 до 96 латинских букв ASCII, цифр или знаков подчёркивания. Имя встроенного алгоритма зарезервировано. Для передачи нескольких аргументов сначала соберите запись или список.

В `examples/rust_algorithms/lis_length_v1.rs` есть пример поиска длины наибольшей строго возрастающей подпоследовательности за O(n log n). В активированном виртуальном окружении из корня проекта укажите каталог и пересоберите расширение.

```powershell
$env:OXIDE_PARSE_ALGORITHMS_DIR = (Resolve-Path .\examples\rust_algorithms).Path
.\.venv\Scripts\maturin.exe develop --release --features full
```

Выражение `T["samples"].xpath("rust:call('lis_length_v1')")` на целых числах `[3, 1, 2, 2, 5, 4]` вернёт `3`. После правок исходников повторите сборку. Cargo читает абсолютный путь при сборке. Указывайте эту папку при каждой следующей сборке, в которой нужны ваши алгоритмы.

Подключайте только доверенный код. Функции выполняются в процессе приложения, в том числе параллельно. Делайте их детерминированными, без ввода-вывода и паник. При некорректных данных возвращайте `Value::Null`. Если вход равен `None`, вызов пропускается. План хранит только имя в обычном шаге XPath. Если в сборке нет нужного алгоритма, загрузка плана завершится ошибкой компиляции. Для несовместимых изменений используйте новое имя, например `lis_length_v2`, и сохраняйте старый файл для прежних планов.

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
