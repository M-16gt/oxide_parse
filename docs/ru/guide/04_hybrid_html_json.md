# Гибрид HTML и JSON

Современные сайты часто хранят половину нужных полей внутри `<script id="__NEXT_DATA__">`, `window.__STATE__`, блоков JSON-LD или тегов `<meta>` вместо видимых элементов HTML. `oxide_parse` позволяет извлекать все эти данные наряду с CSS-селекторами в одной схеме.

```python
from pprint import pprint
from oxide_parse import T, compile

html = """
<html>
<head>
  <meta property="og:title" content="ThinkPad X1">
  <meta property="og:image" content="/img/x1.jpg">
  <script type="application/ld+json">
    {"@context": "https://schema.org", "@type": "Product", "name": "ThinkPad X1", "offers": {"price": "1299.50"}}
  </script>
</head>
<body>
  <h1>ThinkPad X1</h1>
  <script id="__NEXT_DATA__" type="application/json">
    {"props": {"pageProps": {"sku": "X1-2024", "stock": 7}}}
  </script>
  <script id="state">window.__STATE__ = {"cart": {"count": 2}};</script>
</body>
</html>
"""

next_data = T.css("script#__NEXT_DATA__").text().parse_json()["props"]["pageProps"]

schema = {
    "title": T.css("h1").text(),
    "sku": next_data["sku"],
    "stock": next_data["stock"],
    "cart": T.css("script#state").text().js_json("window.__STATE__")["cart"]["count"],
    "og_image": T.meta_tags(values="first")["og:image"].url(),
    "ld_price": T.json_ld("Product")[0]["offers"]["price"].float(),
}

plan = compile(schema, backend="auto")
data = plan.extract(html, meta={"base_url": "https://shop.example"})
pprint(data, sort_dicts=False)
```

```text
{'title': 'ThinkPad X1',
 'sku': 'X1-2024',
 'stock': 7,
 'cart': 2,
 'og_image': 'https://shop.example/img/x1.jpg',
 'ld_price': 1299.5}
```

Если убрать из этой схемы только `ld_price`, всё остальное извлечение целиком выполнится на однопроходном движке `stream`.

## `parse_json()` для JSON внутри `<script>`

`T.css("script#__NEXT_DATA__").text().parse_json()` разбирает текст элемента как JSON, после чего `["key"]`, `[0]` и `.map(...)` работают обычным образом.

Почему это остаётся быстрым:

- Локальный оптимизатор объединяет `.parse_json()["props"]["pageProps"]["sku"]` в один поиск `json_path`: промежуточные объекты обходятся по ссылке, а копируется наружу только итоговое значение.
- Разобранные JSON-строки (от 512 байт) кэшируются на время прогона документа: если три поля читают разные ветки `__NEXT_DATA__`, JSON парсится один раз.
- Полностью поддерживается в `stream`.

## `js_json()` для присваиваний в JavaScript

Когда данные лежат внутри `window.__INITIAL_STATE__ = {...};` или `var data = JSON.parse("...");`, а не в виде чистого JSON, используйте `.js_json("var_name")`:

```python
html_js = '<script id="init">window.__STATE__ = {"user": {"id": 42}};</script>'
schema = {"uid": T.css("script#init").text().js_json("window.__STATE__")["user"]["id"]}
plan = compile(schema, backend="auto")
print(plan.engine, plan.extract(html_js))
```

```text
stream {'uid': 42}
```

Вызов `.js_json()` без аргумента извлекает первый литерал `{...}` или `[...]` в теле скрипта. Результаты кэшируются по паре `(node, var_name)` в рамках одного прогона документа и работают в `stream`.

Частая ошибка: писать `T.css("script").text().js_json(...)` на странице, где первым тегом `<script>` идёт аналитика или JSON-LD. Всегда уточняйте селектор (`script#init`, `script:not([type])` и т. д.). Также учтите, что `js_json` читает только JSON-литералы и строки `JSON.parse("...")` — он не исполняет произвольные функции или выражения JS.

## `T.json_ld()`

Собирает все блоки `<script type="application/ld+json">` на странице, разворачивает массивы верхнего уровня и списки `@graph`, снимает обёртки `<!-- ... -->` и игнорирует некорректные блоки JSON:

```python
schema = {
    "all": T.json_ld(),
    "price": T.json_ld("Product")[0]["offers"]["price"].float(),
}
data = compile(schema, backend="auto").extract(html)
print(data["price"], len(data["all"]))
```

```text
1299.5 1
```

Фильтрация по `schema_type="Product"` сопоставляет как строковые, так и списочные значения `@type`, а также полные URI вроде `https://schema.org/Product`. Требует DOM-движок (`auto` выбирает `lite` или `scraper`).

## `T.meta_tags()`

Собирает теги `<meta property="..." content="...">` и `<meta name="..." content="...">` в словарь с ключами в нижнем регистре:

```python
meta_html = """
<html><head>
  <meta property="og:title" content="Product">
  <meta property="og:image" content="/1.jpg">
  <meta property="og:image" content="/2.jpg">
  <meta name="description" content="Summary">
</head><body></body></html>
"""

schema = {
    "og": T.meta_tags(),
    "first_img": T.meta_tags(values="first")["og:image"].url(),
    "all": T.meta_tags(prefixes=[], values="list"),
}
plan = compile(schema, backend="auto")
data = plan.extract(meta_html, meta={"base_url": "https://shop.example"})
print("engine:", plan.engine)
pprint(data, sort_dicts=False)
```

```text
engine: stream
{'og': {'og:title': 'Product', 'og:image': ['/1.jpg', '/2.jpg']},
 'first_img': 'https://shop.example/1.jpg',
 'all': {'og:title': ['Product'],
         'og:image': ['/1.jpg', '/2.jpg'],
         'description': ['Summary']}}
```

По умолчанию `prefixes` равен `("og:", "twitter:")`. Передайте `prefixes=[]`, чтобы сохранить все теги `<meta>`, или укажите свой кортеж/список, например `("og:", "article:")`.

Режим `values` управляет повторяющимися тегами вроде `og:image`:
- `"auto"` (по умолчанию): одиночное вхождение остаётся `str`, несколько вхождений становятся `list`.
- `"first"`: всегда `str` (первое вхождение) — безопасно передавать сразу в `.url()` или `.strip()`.
- `"list"`: всегда `list`.

`T.meta_tags()` работает в `stream` и прекращает разбор, как только открывается `<body>`. Если сайт помещает теги `<meta>` внутрь `<body>`, компилируйте схему с `backend="html"`.

## Статические преобразования и видимость элементов

Когда данные спрятаны в атрибутах или строковых литералах JS вместо обычного текста DOM, используйте чистые статические преобразования (без `eval` и сети) вместе с `.visibility()` / `.visible()`:

```python
import base64

b64 = base64.b64encode(b"<h2>Book</h2>").decode("ascii")
doc = (
    f'<button onclick="openBook(\'BK-42\')">Open</button>'
    f'<button style="display:none" onclick="openBook(\'BK-43\')">Hidden</button>'
    f'<div data-html="{b64}"></div>'
    f'<img src="data:text/plain;base64,SGVsbG8=">'
)
vis_schema = {
    "shown": T.css("button").visible("static").map(T.attr("onclick").js_call().arg(0)),
    "title": T.css("[data-html]").attr("data-html").base64_decode().parse_html(T.css("h2").text()),
    "uri_text": T.css("img").attr("src").parse_data_uri(encoding="utf-8")["text"],
}
print(compile(vis_schema, backend="lite").extract(doc))
```

```text
{'shown': ['BK-42'], 'title': 'Book', 'uri_text': 'Hello'}
```

Режим `.visibility("static")` учитывает только самодостаточные правила: `style="..."`, атрибут `hidden` и внутренние теги `<style>` (`display`, `visibility`, `opacity`). При наличии внешних стилей `<link rel="stylesheet">`, правил `@media` или исполняемых `<script>` возвращается `state="unknown"` без ложной уверенности. Для проверки реальных вычисленных стилей передайте результат `browser_visibility_script()` в `meta={"visibility": snapshot}` при `mode="browser"`. Аналогично `.decode_jwt_unverified()` всегда выставляет `"verified": False` и предназначен только для диагностики.
