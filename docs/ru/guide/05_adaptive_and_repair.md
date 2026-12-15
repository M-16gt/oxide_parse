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
3. Если селектор перестал срабатывать, движок оценивает кандидатов во всей текущей области поиска. В режиме `missing`, пока на странице остался прежний тег, другой тег участвует в сравнении при совпадении непустого текста или хотя бы одного атрибута с непустым значением. В режиме `strict` близкий по оценке кандидат с другим текстом может остановить восстановление, даже если он находится в конце длинной страницы.
4. Когда сходство `>= threshold` (по умолчанию `0.5`), возвращается лучшее совпадение, которое также сохраняется под ключом `key#healed`. Базовый отпечаток никогда не перезаписывается, поэтому последующие запуски сравниваются с обоими.

`adaptive` требует DOM-движок (`scraper` или `lite`), поэтому `backend="auto"` уходит со `stream`.

Если вместо контента иногда появляется CAPTCHA или экран загрузки, вызывайте `plan.extract_or_repair(html, protect_fingerprints=True)`. Проверка работает с переданным снимком HTML, в том числе в байтах. При обнаружении CAPTCHA вы получите `data=None` и описание причины в `errors`. Сохранённый отпечаток останется прежним. Следующий снимок с контентом передайте тому же плану. CAPTCHA в `validation_samples` также блокирует предложенное восстановление. Распознавание основано на эвристиках, поэтому для критичных полей задайте контракт данных.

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

## Adaptive v3 (`verify`, `sampled`, `strict`, `role`)

По умолчанию `T.css(..., adaptive="key")` сохраняет режим `mode="missing"`: релокация срабатывает только когда базовый селектор не нашёл ни одного узла. Если после редизайна старый класс остался на элементе с другим смыслом (например, `<del class="price">100</del><strong class="now">70</strong>`), включите семантическую проверку:

```python
from oxide_parse import T, compile

plan = compile(
    {"price": T.css(".price", adaptive="price", mode="verify", role="price").text().price()},
    backend="lite",
)
_ = plan.extract('<div><span class="price">$100</span></div>')
out = plan.extract('<div><del class="price">$100</del><strong class="now">$70</strong></div>')
assert out["price"]["amount"] == 70.0
```

- `mode="missing"` (по умолчанию) — релокация только при 0 совпадениях базового селектора.
- `mode="verify"` — сверяет найденный узел с сохранённым отпечатком (исключая зачёркнутые `<del>`/`<s>`/`<strike>` элементы и дочерние зачёркнутые цены внутри контейнера для ценовой роли или когда эталон не был зачёркнут) и сужает/переносит селектор при падении оценки ниже `threshold`.
- `mode="sampled"` — запускает проверку каждый `N`-й вызов (`sample_rate`, по умолчанию `10`, либо доля вроде `0.2`), смещая стартовую позицию карточки между документами и временно повышая режим до `verify` с повторной проверкой уже пройденных карточек документа при обнаружении деградации. У каждого адаптивного ключа своя стартовая позиция. Подстраница из `follow` или `paginate` сдвигает её только для ключей, которые использует.
- `mode="strict"` — проверяет совпадение по отпечатку и отклоняет неоднозначных кандидатов по порогу отрыва (`min_margin`): при близкой оценке двух узлов или конкурирующих цен внутри контейнера возвращается `None` с записью в `misses`, а не случайный элемент.

## Селекторы `T.label` и `T.repeated`

- `T.label(labels, *, relation="next", exact=True, exclude=None)` находит значение по синонимам метки (например, `["Price", "Стоимость"]`) и структурной связи в DOM (`"next"`, `"row"`, `"dd"`, `"for"`), отсеивая зачёркнутые элементы и негативные метки вроде старой или ежемесячной цены.
- `T.repeated(*, min_items=2, similarity=0.6)` автоматически выделяет основную группу повторяющихся карточек (медоид по структуре), игнорируя навигацию, шапку, подвал и одиночные рекламные блоки.

## Контракты устойчивости, изолированный ремонт и реестр схем

Модуль `oxide_parse.resilience` обеспечивает проверку качества данных и защиту сохранённых отпечатков без сетевого ввода-вывода:

- `DataContract` и `evaluate_contract()` проверяют типы полей, `required` / `required_if`, `min_coverage`, `min_complete_ratio`, `unique_key` и безопасные AST-ограничения без `eval`/`exec`.
- `plan.extract_or_repair(..., contract=..., validation_samples=[...], protect_fingerprints=True, on_reject="pre_repair"|"null"|"raise")` сначала классифицирует страницу (`auth_wall`, `challenge_stub`, `incomplete_shell`, `empty_results`) и проверяет кандидата ремонта на изолированной копии `Plan` в памяти до изменения `self` или `adaptive_store`, не возвращая ошибочные данные отклонённого ремонта.
- `SchemaRegistry` хранит версии схем и отпечатков по ключу `(domain, template)` с проверкой контракта начиная с v1, атомарной записью и мгновенным откатом `rollback()`.
- `SmartPlan` объединяет `Plan`, `DataContract`, классификатор страниц и изолированный ремонт в один высокоуровневый интерфейс, проверяя контракт при каждом вызове (`on_violation="null"|"raise"|"keep"`, `ContractViolationError`).
- `SmartPlan.diagnose(html, *, schema=None, meta=None) -> DiagnosticReport` и `SmartPlan.inspect(html, *, mode="normal"|"diagnose", ...)` выполняют изолированное диагностическое чтение на заблокированных страницах и заглушках без изменения отпечатков в памяти/на диске, `sample_state` и без вызова `fetch`/`repair`/`follow`/`paginate`.

### Маршрутизация нескольких шаблонов

Когда один URL отдаёт несовместимые разметки (например, карточный DOM, таблицу или страницу только с JSON-LD), отделите распознавание шаблона от извлечения через `TemplateRouter` либо `SchemaRegistry.route()` / `SchemaRegistry.resolve(..., mode="auto")`:

```python
from oxide_parse import (
    T,
    DataContract,
    FieldSpec,
    StructuredSourceSpec,
    TemplateMatchSpec,
    TemplateRouter,
    TemplateVariant,
)

contract = DataContract(
    kind="object",
    fields={"sku": FieldSpec(type="string", required=True), "price": FieldSpec(type="int", required=True)},
)
router = TemplateRouter(
    [
        TemplateVariant("card", {"sku": T.css("main[data-sku]").attr("data-sku"), "price": T.css("main[data-sku] .price").map(T.text().strip())}, TemplateMatchSpec(root_css="main[data-sku]")),
        TemplateVariant("table", {"sku": T.css("table[data-sku]").attr("data-sku"), "price": T.css("table[data-sku] td").map(T.text().strip())}, TemplateMatchSpec(root_css="table[data-sku]")),
    ],
    structured_sources=[StructuredSourceSpec.json_ld_product("ld")],
    contract=contract,
)
assert router.route('<table data-sku="42"><tr><td>70</td></tr></table>', expected={"sku": "42"}).as_tuple() == (
    "table",
    {"sku": "42", "price": 70},
)
```
