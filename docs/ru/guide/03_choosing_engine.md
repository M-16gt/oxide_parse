# Выбор движка

Короткий ответ: используйте `backend="auto"`, если нет конкретной причины поступить иначе. Ниже описано, как `auto` выбирает движок и когда имеет смысл указывать его явно.

## Движки

| `backend=` | Тип | Когда использовать | XPath | `adaptive` | `:scope` |
|---|---|---|---|---|---|
| `auto` | автоматический | выбор по умолчанию для большинства схем | через DOM | через DOM | да |
| `stream` | один проход, без DOM | каталоги, метаданные, большие страницы | нет | нет | да |
| `lite` | arena DOM | всё непотоковое, `:contains()` | да | да | да |
| `scraper` | html5ever DOM | битый HTML, требующий полных правил HTML5 | да | да | нет |
| `xml` | XML arena DOM | Sitemaps, RSS/Atom-ленты, CDATA, пространства имён XML | да | да | да |
| `json` | данные | запуск схем напрямую поверх JSON | нет | нет | нет |

Также есть `html`: лучший встроенный при сборке DOM-движок (сначала `scraper`, затем `lite`). Именно он используется в `compile()` по умолчанию, если `backend` не передан.

Когда `backend="auto"` компилирует схему, он сначала пробует `stream` и откатывается на `html`, если что-либо требует DOM (а `html` откатывается на `lite`, если схема использует `:scope`, `:disabled`, `:enabled`, `:checked` или `:any-link`, которые `scraper` отклоняет). Во время выполнения `auto` также автоматически переходит со `stream` на `scraper`, как только встречает в документе некорректно вложенные теги форматирования через границы блоков или потерянное табличное содержимое, требующее перепривязки в DOM.

## Инспекция плана

```python
from oxide_parse import T, compile

schema = {
    "title": T.css("h1").text().strip(),
    "links": T.css("a").map(T.attr("href")),
}
plan = compile(schema, backend="auto")
print(plan.engine)
print(plan.explain())
```

```text
stream
stream program (single pass, no DOM):
  title: css "h1" #0 -> text (+1 value ops)
  links: records of css "a" #1
      : item -> attr("href") (+0 value ops)

Plan (backend: lite)
selectors: 2 unique
  #0 css "h1"
  #1 css "a"
follow sub-plans: 0
optimisations applied: 1
  - select|text/attr/html -> select_first|... (early exit)
root:
  object
    title:
      select_first[css "h1" #0] | text | strip
    links:
      select[css "a" #1] | map
        body:
          attr("href")

auto fallback: switches to DOM/scraper on cross-block adoption agency or stray table content
```

Верхний блок показывает потоковую программу захвата: какие селекторы отслеживаются во время байтового прохода и какая постобработка выполняется над каждым захваченным значением. Под ним расположено скомпилированное представление плана с дедуплицированными селекторами и локальными оптимизациями (например, `select | text` переписывается в `select_first`, чтобы поиск останавливался на первом элементе).

## Что вызывает откат с `stream`

`stream` держит в памяти только стек открытых тегов и собранные значения, поэтому всё, что требует просмотра DOM назад или вверх, не может выполняться в нём:

- `xpath()`, `parent()`, `root()`, `filter()`, `kv()`;
- селекторы с `adaptive=`;
- `follow(...)`, `paginate(...)`, вложенные объектные схемы внутри полей;
- возможности CSS: комбинаторы соседей `+` и `~`, `:last-child`, `:only-child`, `:nth-last-child()`, `:nth-last-of-type()`, `:last-of-type`, `:only-of-type`, `:empty`, `:has()`, `:contains()`;
- `T.json_ld()`, `T.sections()`, `T.group_by()`, `.markdown()`, `.distill()`.

Что *поддерживается* в потоковом режиме: `css(...).text()/attr()/has_attr()/exists()/count()`, списки карточек `css(".card").map({...})` на основе этих захватов, `text(sep, strip, br, without)`, `:scope`, `.url()`, `.parse_json()`, `.js_json()`, `T.meta_tags()`, `on_error` и все чистые операции над значениями (`strip`, `float`, `regex`, `slice`, `default` и т. д.).

Если передать `backend="stream"` явно для схемы, которая не может выполняться потоково, возникнет ошибка с указанием операции, потребовавшей DOM:

```python
try:
    compile({"n": T.css("li:has(> a)").count()}, backend="stream")
except Exception as e:
    print(e)
```

```text
compile error at `$`: schema cannot be streamed: selector "li:has(> a)" uses :has / :contains / :last-child / :only-child / :empty
```

При `backend="auto"` та же схема незаметно переключится на DOM-движок:

```python
plan = compile({"title": T.xpath("//h1").text()}, backend="auto")
print(plan.engine)
```

```text
scraper
```

## Ранний выход

`stream` прекращает сканирование байтового потока HTML, как только вычислено каждое одиночное поле. Самый большой выигрыш достигается для метаданных в `<head>`: `T.meta_tags()` находится в `<head>`, поэтому поток останавливается сразу при открытии `<body>`. На странице размером 875 KiB чтение `og:title` с `auto` заняло 1,4 мс против 82 мс при полной сборке DOM (замер v8.5).

Если добавить в ту же схему общестраничный список `.map(...)`, `stream` должен дочитать документ до конца, чтобы собрать все карточки.

## Когда выбирать движок явно

- **`:contains()`**: реализован только в `lite` (`scraper` отклоняет его; передавайте `backend="lite"`). Избегайте голого `*:contains("...")`, так как текст кандидатов сканируется на каждом совпадении — сужайте тегом или классом вроде `li:contains("Sale")`.
- **`:has()`**: поддерживается как в `lite`, так и в `scraper`.
- **Некорректный HTML**: сломанные таблицы или незакрытые теги, требующие полных правил HTML5 adoption agency и foster parenting. `scraper` запускает полноценный `html5ever`; `lite` использует быстрый arena-построитель, покрывающий основные правила восстановления HTML. Чтобы исключить квадратичное замедление `html5ever` на злонамеренной разметке, `scraper` проверяет безопасные пределы парсинга (`MAX_NESTING_DEPTH = 512`, `MAX_ATTRS_PER_TAG = 2048`) и сразу завершает вызов с `OxideParseError` при их превышении — для недоверенного HTML используйте `backend="lite"` или `backend="stream"` (либо `backend="auto"` с `engine_strict=True`).
- **Бенчмарки**: передавайте имя движка явно, чтобы сравнивать сопоставимые конфигурации.

## Движки как фичи сборки

Движки компилируются через флаги Cargo; wheel-пакеты на PyPI собираются с `--features full`.

```python
import oxide_parse

for e in oxide_parse.engines():
    print(e.name, e.kind, e.xpath)
```

```text
scraper dom True
lite dom True
stream stream False
json data False
xml dom True
```

Сборка с выборочным набором:

```bash
uv run maturin develop --release --features full                                      # все движки
uv run maturin develop --release --no-default-features --features "lite,stream,json"  # без html5ever
```

Запрос исключённого движка выбрасывает ошибку с названием флага Cargo, который нужно включить. И `distill()`, и `.distill()` требуют `lite`.

## Схемы поверх JSON

`backend="json"` запускает тот же DSL извлечения напрямую поверх JSON-документов, используя навигацию по ключам и индексам вместо CSS:

```python
schema = {"users": T["users"].map({"name": T["name"], "age": T["age"].int()})}
plan = compile(schema, backend="json")
print(plan.extract({"users": [{"name": "Alice", "age": "31"}]}))
```

```text
{'users': [{'name': 'Alice', 'age': 31}]}
```

На вход можно передавать строки JSON, UTF-8 `bytes` или уже разобранные объекты Python (`dict` / `list`).
