# Спецификация IR (`Expr` и `Op`)

IR — это промежуточное представление схемы в формате JSON/YAML. `to_ir(schema)` компилирует Python DSL (`T`) в IR, `decompile(ir)` восстанавливает Python-код из IR, а Rust `Plan::compile` выполняет IR напрямую.

Машиночитаемая JSON Schema (Draft 2020-12): [ir.schema.json](../../../python/oxide_parse/ir.schema.json) (также возвращается через `oxide_parse.ir_schema()`). Единым источником истины является [ir_spec.py](../../../python/oxide_parse/ir_spec.py), проверяемый относительно JSON Schema и Rust AST командой `python scripts/gen_ir_schema.py --check`.

## Узлы `Expr`

Каждый узел `Expr` представляет собой JSON-объект ровно с одним из следующих четырёх ключей:

| Вид | Структура | Назначение |
|---|---|---|
| `pipe` | `{"pipe": [op, ...]}` | Последовательность операций, вычисляемых над текущим контекстом |
| `object` | `{"object": {"field": expr, ...}}` | Словарь именованных выражений полей |
| `list` | `{"list": [expr, ...]}` | Список подвыражений |
| `lit` | `{"lit": <json_value>}` | Любое JSON-совместимое литеральное значение |

## Операции `Op`

### Единичные операции (`UNIT_OPS`)

Сериализуются внутри `"pipe"` как обычные строки:

- Навигация: `"parent"`, `"children"`, `"root"`, `"first"`, `"last"`, `"one"`.
- Извлечение: `"text"`, `"own_texts"`, `"doctype"`, `"main_content"`, `"html"`, `"inner_html"`, `"index"`.
- Коллекции и null: `"count"`, `"len"`, `"exists"`, `"required"`, `"non_empty"`.
- Строки: `"strip"`, `"lower"`, `"upper"`.
- Преобразования и логика: `"int"`, `"float"`, `"bool"`, `"parse_json"`, `"not"`.
- `"abs"` и `"neg"` вычисляют модуль числа и меняют его знак соответственно.

`"len"` считает символы Unicode, элементы списка или ключи объекта. Для `null` операция сохраняет `null`, а `"count"` возвращает ноль. Сокращение DSL `T.css_one("h1")` записывается как `{"pipe": [{"css": "h1"}, "one"]}` и возвращает `null`, если число совпадений отличается от одного.

### Скалярные операции с одним аргументом

Сериализуются как `{"<name>": arg}`:

| Операция | Тип аргумента | Назначение |
|---|---|---|
| `css` | `str` | CSS-селектор |
| `xpath` | `str` | Выражение XPath 1.0 |
| `key` | `str` | Поиск по ключу объекта |
| `attr` | `str` | Чтение атрибута |
| `has_attr` | `str` | Проверка наличия атрибута |
| `meta` | `str` | Поиск ключа в словаре метаданных |
| `split` | `str` | Разбиение строки по разделителю |
| `join` | `str` | Объединение списка по разделителю |
| `at` | `uint` (`int >= 0`) | Индекс элемента с нуля (`at` в Python также обрабатывает отрицательные индексы; JSON Schema проверяет `uint`; для общих срезов используйте `slice`) |

*Примечание:* `python/oxide_parse/ir_spec.py` определяет `at` как `uint`.

### Операции над выражениями

Сериализуются как `{"<name>": <Expr>}` (или `{"coalesce": [<Expr>, ...]}`):

- `map`, `flat_map`, `filter`
- `default`, `parse_html`
- `eq`, `ne`, `contains`, `starts_with`, `ends_with`
- `and`, `or`
- `coalesce` (`list[Expr]`)
- `add`, `sub`, `mul`, `div`, `pow`
- `rsub`, `rdiv`, `rpow`

Выражение операнда вычисляется в том же контексте, что и цепочка. Для текущего значения `x` операция `{"sub": {"lit": 2}}` вычисляет `x - 2`, а `{"rsub": {"lit": 2}}` вычисляет `2 - x`. Для деления и возведения в степень порядок меняется так же. Арифметика сохраняет `null` и возвращает целочисленный ноль при любом знаке нуля. XPath сохраняет знак нуля.

### Структурированные операции (`STRUCT_OPS`)

Сериализуются как `{"<name>": {field: value, ...}}`:

| Операция | Поля (`*` = обязательное) |
|---|---|
| `slice` | `start?: int \| null`, `stop?: int \| null` |
| `text_opts` | `sep?: str`, `strip?: bool`, `without?: str \| null`, `br?: str \| null`, `deep?: bool \| null` |
| `comments` | `deep?: bool \| null` |
| `table` | `mode?: "records" \| "grid" \| "split" \| null`, `strip?: bool \| null`, `header_sep?: str \| null` |
| `markdown` | `without?: str \| null` |
| `distill` | `keep?: uint \| null`, `max_text?: uint \| null`, `max_chars?: uint \| null` |
| `adaptive` | `css*: str`, `key*: str`, `threshold?: float \| null`, `list?: bool \| null`, `mode?: "missing" \| "verify" \| "sampled" \| "strict" \| null`, `role?: str \| null`, `sample_rate?: posint \| null` |
| `repeated` | `min_items?: posint \| null`, `similarity?: float \| null` |
| `map_opts` | `body*: Expr`, `on_error?: "raise" \| "null" \| "skip"` |
| `resolve_url` | `base?: Expr \| null`, `schemes?: list[str] \| null` |
| `js_json` | `var?: str \| null` |
| `sections` | `header*: str`, `items?: str \| null` |
| `group_by` | `header*: str`, `items?: str \| null` |
| `json_ld` | `schema_type?: str \| null`, `resolve_refs?: bool \| null` |
| `microdata` | `schema_type?: str \| null` |
| `next_flight` | `key?: str \| null` |
| `meta_tags` | `prefixes?: list[str]`, `values?: "auto" \| "first" \| "list" \| null` |
| `replace` | `from*: str`, `to*: str` |
| `regex` | `pattern*: str`, `group?: uint` |
| `regex_all` | `pattern*: str`, `group?: uint` |
| `if` | `cond*: Expr`, `then*: Expr`, `otherwise*: Expr` |
| `min_by` | `key*: Expr`, `unique?: bool` |
| `max_by` | `key*: Expr`, `unique?: bool` |
| `unique` | `by?: Expr \| null`, `keep?: "first" \| "last" \| null` |
| `parse_srcset` | `pick?: "max" \| "min" \| null`, `min_width?: posint \| null`, `min_density?: float \| null` |
| `price` | `decimal?: str \| null`, `currency?: str \| null` |
| `link_header` | `rel?: str \| null` |
| `parse_html` | `<Expr>` или `schema*: Expr`, `fragment?: str \| null` |
| `visibility` | `mode?: "static" \| "browser" \| null` |
| `visible` | `mode?: "static" \| "browser" \| null`, `include_unknown?: bool \| null` |
| `style` | `name?: str \| null` |
| `js_call` | `name?: str \| null`, `arg?: uint \| null`, `strict?: bool \| null` |
| `js_string` | `var?: str \| null`, `max_bytes?: posint \| null` |
| `base64_decode` | `encoding?: str \| null`, `urlsafe?: bool \| null`, `padding?: "strict" \| "optional" \| null`, `max_bytes?: posint \| null`, `on_error?: "raise" \| "null" \| null` |
| `parse_data_uri` | `encoding?: str \| null`, `verify_format?: bool \| null`, `max_bytes?: posint \| null` |
| `url_decode` | `mode?: "url" \| "form" \| null`, `encoding?: str \| null`, `max_bytes?: posint \| null` |
| `hex_decode` | `encoding?: str \| null`, `max_bytes?: posint \| null` |
| `decode_jwt_unverified` | `max_bytes?: posint \| null` |
| `follow` | `request*: Expr`, `meta?: Expr \| null`, `schema*: Expr`, `format?: "html" \| "json" \| "xml" \| null`, `on_error?: "raise" \| "null" \| null` |
| `paginate` | `items*: Expr`, `next*: Expr`, `meta?: Expr \| null`, `max_pages?: posint \| null`, `max_items?: posint \| null`, `unique_by?: Expr \| null`, `keep?: "first" \| "last" \| null`, `on_error?: "raise" \| "stop" \| "null" \| null` |

`min_by` и `max_by` вычисляют числовой ключ `key` один раз для каждого элемента и возвращают исходный элемент с минимальной или максимальной оценкой. Они пропускают ключи со значением `null` и возвращают `null`, если оценок не осталось. По умолчанию выбирается первый элемент с лучшей оценкой. При `unique: true` совпадение лучших оценок даёт `null`.

## Валидация IR

`oxide_parse.validate_ir(ir, backend="auto") -> list[str]` обходит всё дерево IR и собирает все ошибки сразу с указанием путей (`$.field[0].op: message`), вместо того чтобы останавливаться на первой. Когда нативный модуль загружен, она также проверяет компиляцию под `backend` (синтаксис CSS/XPath и совместимость с движком).

Эквиваленты в CLI:

```bash
oxide-parse validate schema.json --backend auto
oxide-parse ir-schema
```
