# Адаптивные селекторы и LLM-восстановление

Когда разметка сайта меняется, обычные CSS-селекторы молча возвращают `None`. `oxide_parse` даёт два уровня защиты: во-первых, перенахождение элементов по отпечаткам (`adaptive`), а во-вторых, компактные полезные нагрузки без сетевого ввода-вывода, которые можно передать в LLM или таблицу подстановок, если вёрстка изменилась до неузнаваемости.

```python
from oxide_parse import T, compile

old_html = '<div id="p1"><h3 class="title">ThinkPad X1</h3><span class="price">$1,299</span></div>'
new_html = '<div id="p1"><h3 class="name">ThinkPad X1</h3><span class="cost">$1,299</span></div>'

schema = {
    "title": T.css("h3.title", adaptive="title").text(),
    "price": T.css(".price", adaptive="price").text().float(),
}
plan = compile(schema, backend="auto")

print("engine:", plan.engine)
print("old:", plan.extract(old_html))
print("new:", plan.extract(new_html))
```

```text
engine: scraper
old: {'title': 'ThinkPad X1', 'price': 1299.0}
new: {'title': 'ThinkPad X1', 'price': 1299.0}
```

## Как работает `adaptive`

1. Пока CSS-селектор срабатывает, обычное извлечение идёт с нулевыми накладными расходами.
2. При первом успешном совпадении с `adaptive="key"` движок сохраняет отпечаток найденного элемента: имя тега, атрибуты, нормализованный текст, путь тегов предков, родителя, соседние теги, потомков и до трёх образцов извлечённых значений `samples`.
3. Если на следующей странице селектор не даёт совпадений, кандидаты (с приоритетом для того же тега) оцениваются относительно сохранённого отпечатка.
4. Когда сходство `>= threshold` (по умолчанию `0.5`), возвращается лучшее совпадение, которое также сохраняется под ключом `key#healed`. Базовый отпечаток никогда не перезаписывается, поэтому последующие запуски сравниваются с обоими.

`adaptive` требует DOM-движок (`scraper` или `lite`), поэтому `backend="auto"` уходит со `stream`.

Для повторяющихся списков карточек ставьте `adaptive` на селектор списка прямо перед `.map(...)`:

```python
old_list = '<ul><li class="card"><b>A</b></li><li class="card"><b>B</b></li></ul>'
new_list = '<ul><li class="row"><b>A</b></li><li class="row"><b>B</b></li></ul>'

list_plan = compile({"items": T.css("li.card", adaptive="cards").map(T.text())})
list_plan.extract(old_list)
print(list_plan.extract(new_list))
```

```text
{'items': ['A', 'B']}
```

Когда селектор списка ломается, механизм перенахождения находит наиболее подходящий элемент и собирает похожих соседей с тем же тегом под тем же родителем.

## Сохранение отпечатков

По умолчанию отпечатки живут в памяти, пока существует `Plan`. Для продакшен-задач сохраняйте их на диск или в собственную базу данных / кэш:

- Файловое хранилище: `compile(schema, adaptive_store="fingerprints.json")`.
- Строка JSON (для Redis, Postgres, S3 или serverless-воркеров без доступного для записи диска):

```python
state = plan.export_adaptive_store()

# В новом процессе воркера:
plan2 = compile(schema, adaptive_state=state)
# Или слияние с существующим планом:
loaded = plan2.import_adaptive_store(state)
print("loaded keys:", loaded)
```

```text
loaded keys: 4
```

Эти 4 ключа — два базовых отпечатка (`title`, `price`) и две восстановленные записи (`title#healed`, `price#healed`).

## Самовосстановление через `extract_or_repair`

Когда разметка меняется слишком сильно и не дотягивает до `threshold`, `adaptive` оставляет в поле `None` и добавляет запись в `misses`. Подключите коллбэк `repair` или `repair_batch` — обычно вызов LLM — чтобы автоматически чинить сломанные селекторы.

`repair_batch` группирует поля, сломавшиеся внутри одного родительского контейнера, в один запрос с общим дистиллированным `skeleton`:

```python
broken_html = '<div id="p1"><div class="card-hdr">Laptop X1 Pro</div><strong class="new-amount">1199</strong></div>'

def ask_llm_batch(batch):
    # В реальном коде здесь в LLM отправляются batch["skeleton"] и batch["fields"].
    keys = [f["key"] for f in batch["fields"]]
    print("repair keys:", keys, "scope:", batch["scope"])
    return {"title": ".card-hdr", "price": ".new-amount"}

res = plan.extract_or_repair(broken_html, repair_batch=ask_llm_batch)
print("data:", res.data)
print("repaired:", res.repaired)
print(res.plan.to_python(), end="")
```

```text
repair keys: ['title', 'price'] scope: container
data: {'title': 'Laptop X1 Pro', 'price': 1199.0}
repaired: True
from oxide_parse import T

schema = {
    'title': T.css('.card-hdr', adaptive='title').text(),
    'price': T.css('.new-amount', adaptive='price').text().float(),
}
```

Внутри `extract_or_repair`:

1. Передаёт в ваш коллбэк дистиллированный `skeleton` каждого пакета (контейнер или всю страницу в качестве запасного варианта) и сломанные `fields` (старый `css`, `fingerprint`, `samples`).
2. Немедленно проверяет каждый возвращённый CSS-селектор парсером движка. Некорректный синтаксис (например, `.price::text`) не роняет выполнение — движок возвращает `previous_error`, чтобы модель могла исправиться при повторной попытке.
3. Повторно запускает извлечение с восстановленными селекторами.
4. Возвращает `RepairResult(data, plan, repaired, errors, misses)`, где `res.plan` — обновлённая копия плана, готовая к сохранению через `res.plan.to_python()` или `.to_json()`.

Чтобы обновить план вручную, вызовите `plan.with_selectors({"price": ".new-amount"})`. Перезаписанные ключи автоматически очищают старые базовые и `#healed`-отпечатки (включая файлы `adaptive_store`), чтобы новый селектор обучился на свежем эталоне.

## Пассивный мониторинг без живых вызовов LLM

Если не хочется делать синхронные вызовы LLM прямо на рабочих скраперах в продакшене, вызывайте `extract_detailed()` или `repair_request()`:

```python
det = plan2.extract_detailed(broken_html)
print("misses:", [m["key"] for m in det.misses])
```

```text
misses: ['title', 'price']
```

`plan.repair_request(broken_html)` собирает самодостаточный JSON-пакет со схемой, `misses` и дистиллированным скелетом страницы (или `None`, если ничего не сломалось), готовый к постановке в очередь на офлайн-восстановление. Готовый системный промпт см. в [docs/ai/prompt_self_healing.md](../ai/prompt_self_healing.md).
