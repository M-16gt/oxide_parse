# Быстрый старт

Всё, что нужно, чтобы написать первую схему и понять, как устроена библиотека. Займёт около пяти минут.

## Установка

При переходе с ошибочно пронумерованных выпусков 9.x укажите точную версию, как показано ниже, и замените ограничения 9.x в файлах зависимостей.

```bash
python -m pip install "oxide-parse==0.9.1.10"
```

Для поддержки YAML-схем (`Plan.from_yaml`, `--format yaml` в CLI): `pip install "oxide-parse[yaml]==0.9.1.10"`.

Из исходников (требуются Rust 1.82+ и Python 3.9+):

```bash
uv sync
uv run maturin develop --release --features full
```

## Первый парсер

```python
from pprint import pprint
from oxide_parse import T, compile

html = """
<h1> Laptops </h1>
<div class="card">
  <a href="/p/1"><h2>ThinkPad X1</h2></a>
  <span class="price">$1,299.50</span>
</div>
<div class="card">
  <a href="/p/2"><h2>MacBook Air</h2></a>
  <span class="soldout">out of stock</span>
</div>
"""

schema = {
    "title": T.css("h1").text().strip(),
    "items": T.css(".card").map({
        "name": T.css("h2").text(),
        "url": T.css("a").attr("href").url(),
        "price": T.css(".price").text().float(),
    }),
}

plan = compile(schema, backend="auto")
data = plan.extract(html, meta={"base_url": "https://shop.example"})
pprint(data, sort_dicts=False)
```

```text
{'title': 'Laptops',
 'items': [{'name': 'ThinkPad X1',
            'url': 'https://shop.example/p/1',
            'price': 1299.5},
           {'name': 'MacBook Air',
            'url': 'https://shop.example/p/2',
            'price': None}]}
```

Что здесь произошло:

- `schema` — обычный словарь Python. Его значения описывают, *что* извлечь, а не императивные циклы. `T` обозначает текущий узел: весь документ на верхнем уровне или каждую карточку `.card` внутри `.map(...)`.
- `compile()` проверяет схему и превращает её в переиспользуемый план. Достаточно скомпилировать один раз, а затем вызывать `plan.extract()` для любого количества страниц.
- `.float()` разобрал `$1,299.50` напрямую — ручной `.replace("$", "")` не понадобился.
- Во второй карточке нет `.price`, поэтому её цена равна `None`, а не исключению. Отсутствующие элементы по умолчанию возвращают `None`.
- `.url()` преобразовал `/p/1` в абсолютный URL с помощью `meta={"base_url": ...}` (или `<base href>` на странице). Если базовый URL не задан ни там, ни там, извлечение завершится явной ошибкой вместо скрытого искажения ссылок.

## Какой движок был выбран

```python
print(plan.engine)
```

```text
stream
```

`backend="auto"` проанализировал схему и убедился, что она может выполниться за один потоковый проход без построения DOM-дерева. Как только схеме понадобится DOM (`xpath`, `parent()`, `adaptive` и т. д.), `auto` переключится на `lite` или `scraper`. Подробнее см. [03_choosing_engine.md](03_choosing_engine.md).

## Обработка некорректных данных

Отсутствующие элементы дают `None`. Когда элемент существует, но его содержимое не удаётся преобразовать (например, `.float()` на `"out of stock"`), извлечение выбрасывает исключение с точным путём к полю:

```python
bad_html = html.replace('class="soldout"', 'class="price"')

try:
    plan.extract(bad_html, meta={"base_url": "https://shop.example"})
except Exception as e:
    print(e)
```

```text
extraction error at `$.items[1].price`: float: no number in "out of stock"
```

Для списков карточек обычно хочется пропустить или обнулить битые записи, а не ронять всю страницу. Используйте `on_error`:

```python
schema = {
    "items": T.css(".card").map({
        "name": T.css("h2").text(),
        "price": T.css(".price").text().float(),
    }, on_error="skip"),
}
plan = compile(schema, backend="auto")

result = plan.extract_detailed(bad_html)
print(result.data)
print(result.errors)
```

```text
{'items': [{'name': 'ThinkPad X1', 'price': 1299.5}]}
[{'path': '$.items[1].price', 'message': 'float: no number in "out of stock"'}]
```

Используйте `on_error="null"`, чтобы подставлять `None` вместо битой записи, не удаляя её из списка.

## Сохранение и декомпиляция схем

Планы аккуратно сериализуются в JSON (или YAML) и обратно в запускаемый исходный код Python — это удобно для хранения схем в базе данных или отправки сгенерированных схем на код-ревью.

```python
from oxide_parse import Plan

text = plan.to_json()
plan2 = Plan.from_json(text, backend="auto")
print(plan2.to_python())
```

```text
from oxide_parse import T

schema = {
    'items': T.css('.card').map({
        'name': T.css('h2').text(),
        'price': T.css('.price').text().float(),
    }, on_error='skip'),
}
```

## Что дальше

- [02_dsl_cheatsheet.md](02_dsl_cheatsheet.md): все операции `T` на одной странице.
- [03_choosing_engine.md](03_choosing_engine.md): чем отличаются движки и как читать `plan.explain()`.
- [04_hybrid_html_json.md](04_hybrid_html_json.md): извлечение `__NEXT_DATA__`, JSON-LD и мета-тегов.
