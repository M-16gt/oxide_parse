# Справочник Python API

Публичные классы, функции и методы `oxide_parse` (`v0.9.0`). Примеры использования приведены в [guide/02_dsl_cheatsheet.md](../guide/02_dsl_cheatsheet.md).

## Функции верхнего уровня (`oxide_parse`)

- `compile(schema, backend="html", *, adaptive_store=None, adaptive_state=None) -> Plan` — компилирует схему (`dict`, `list`, `Expr` или литерал) в переиспользуемый `Plan`. `backend`: `"html"`, `"auto"`, `"stream"`, `"lite"`, `"scraper"`, `"json"`.
- `extract(source, schema, backend="html", *, meta=None, fetch=None, repair=None, repair_batch=None) -> Any` — разовое извлечение (компилирует схему при каждом вызове; для повторного использования предпочтительнее `compile`).
- `to_ir(schema) -> dict` — преобразует схему в JSON-совместимое IR.
- `decompile(ir: dict, name: str = "schema") -> str` — преобразует IR обратно в исходный код Python DSL. Повторяющиеся длинные выражения могут стать именованными переменными без изменения IR. В пределах документа DOM-план повторно использует последнюю строку `T.css(...).map(T.text()).join(...)` при совпадении узла, CSS-селектора и разделителя. Остальные операции выполняются отдельно.
- Для соседних полей, элементов списка и ветвей coalesce DOM-планы также могут повторно использовать первое совпадение CSS и общие операции над строкой (текст или атрибут, strip, смена регистра, replace, regex). Кэш действует в пределах одного документа с привязкой к исходному узлу. Порядок выбора ветвей и независимые запросы сохраняются.
- `if_(cond, then, otherwise=None) -> Expr` — условная ветка, вычисляемая в текущем контексте.
- `coalesce(*alternatives) -> Expr` — первое не-`None` выражение из аргументов.
- `follow(request, schema, meta=None, *, format=None, on_error="raise") -> Expr` — подзапрос к связанному документу (см. «Подзапросы и пагинация» ниже).
- `paginate(items, next, *, max_pages=None, max_items=None, meta=None, unique_by=None, keep="first", on_error="raise") -> Expr` — собирает `items` со страниц, связанных запросами `next` (см. «Подзапросы и пагинация» ниже).
- `decode_html(data, encoding=None, content_type=None) -> str` — декодер байтов HTML по правилам WHATWG (BOM > `encoding` > `Content-Type` > `<meta>` > `<?xml>`; кодеки вне WHATWG и нетекстовые преобразования вроде `utf-7` и `unicode_escape` игнорируются с откатом на UTF-8).
- `extract_pdf_text(source, *, ocr=None, allow_paths=True) -> str` — извлекает встроенный текст PDF (`FlateDecode` / `ToUnicode` CMap) с опциональным откатом к `ocr(pdf_bytes)`. Применяет линейное сканирование и защитные лимиты (128 МиБ вход, 64 МиБ на поток, 128 МиБ суммарно, 65 536 записей CMap); передайте `allow_paths=False` для недоверенных `str`/`PathLike`.
- `distill(html: str | bytes | bytearray, keep: int = 2, max_text: int = 80, max_chars: int = 20000) -> str` — компактный HTML-скелет для людей или LLM-промптов. Требует движок `lite`.
- `markdown(html: str, selector: str = "body", *, without: str | None = None, backend: str = "html") -> str` — преобразует страницу или элемент в Markdown (`""`, если `selector` ничего не нашёл). Требует DOM-движок.
- `validate_ir(ir, backend: str = "auto") -> list[str]` — возвращает все структурные проблемы и ошибки компиляции с их путями (`$.items[0].price: ...`). Принимает словарь IR, строку JSON или DSL-схему и никогда не выбрасывает исключений.
- `ir_schema() -> dict` — JSON Schema (Draft 2020-12) формата IR.
- `engines() -> list[EngineInfo]` — движки, скомпилированные в текущей сборке.

---

## DSL `T` (`Expr`)

`T` — пустой корневой объект `Expr`. Цепочки иммутабельны: каждый метод возвращает новый `Expr`.

### Навигация по документу и значениям

> **Движки:** `stream` · `lite` · `scraper` · `json` (для `key`/`at`/`slice`/`first`/`last`) | **Откат в `auto`:** `css` (без `+ ~ :has :contains :last-child :only-child :nth-last-* :last-of-type :only-of-type :empty` и `adaptive`), `:scope`, `key`, `at`, `slice`, `rest`, `first`, `last` работают в `stream`; `xpath`, `parent`, `children`, `root`, `adaptive` переключаются на DOM.

- `T.css(selector: str, *, adaptive: str | None = None, threshold: float | None = None, mode: str = "missing", role: str | None = None, sample_rate: float | int | None = None)` — поиск элементов по CSS. При `adaptive="key"` сохраняет отпечаток элемента при первом совпадении и находит лучшего кандидата (`>= threshold`, по умолчанию `0.5`), когда селекторы ломаются. `mode="verify" | "sampled" | "strict"` включает семантическую сверку с отпечатком (игнорируя зачёркнутые цены для ценовой роли и отклоняя неоднозначных кандидатов в режиме `"strict"`). Передача `threshold`, `mode`, `role` или `sample_rate` без `adaptive` вызывает `TypeError`.
- `T.xpath(selector: str)` — вычисление XPath 1.0 (только DOM-движки).
- `T.parent()` — родительский элемент.
- `T.children()` — дочерние элементы (на одном узле `map`/`count`/`first` также итерируют по его дочерним элементам).
- `T.root()` — корневой элемент документа.
- `T.key(name: str)` / `T[name]` — ключ объекта (JSON, `parse_json()`, `js_json()`, `json_ld()`, `meta_tags()`).
- `T.at(i: int)` / `T[i]` — элемент по неотрицательному индексу с нуля (используйте `.last()` или `.slice(-1)` для отсчёта с конца).
- `T.first()` / `T.last()` — первый / последний элемент.
- `T.slice(start: int | None = None, stop: int | None = None)` / `T[start:stop]` — срез списка узлов, JSON-списка, строки (по символам Unicode) или дочерних элементов одного узла. Срезы с шагом (`T[::2]`) не поддерживаются.
- `T.rest()` — псевдоним для `T.slice(1)` (пропускает заголовок внутри `group_by(...).map(...)`).

### Извлечение из узлов

> **Движки:** `text`, `attr`, `has_attr`, `meta`, `index` работают в `stream` · `lite` · `scraper`; `html`, `inner_html`, `markdown`, `distill` требуют DOM-движок.

- `T.text(sep: str | None = None, *, strip: bool = False, without: str | None = None, br: str | None = None)` — текст первого найденного узла (потомки `<script>`/`<style>` исключаются, если не выбраны напрямую).
  - `sep`: строка-разделитель, вставляемая между фрагментами текста;
  - `strip=True`: обрезает пробелы у каждого фрагмента и отбрасывает пустые;
  - `without=".ad, .promo"`: CSS-селектор поддеревьев, которые нужно исключить;
  - `br="\n"`: строка, подставляемая для тегов `<br>` вместо `sep`.
- `T.attr(name: str)` — значение атрибута первого узла (`None`, если отсутствует).
- `T.has_attr(name: str)` — `True`, если у первого узла есть атрибут (включая булевы флаги вроде `<button disabled>`).
- `T.html()` / `T.inner_html()` — внешний / внутренний HTML первого узла.
- `T.markdown(*, without: str | None = None)` — преобразует первый узел в Markdown.
- `T.distill(keep: int = 2, max_text: int = 80, max_chars: int = 20000)` — компактный скелет первого узла (прямой обход арены в `lite`, перепарсинг HTML в `scraper`; требует фичу `lite`).
- `T.meta(key: str)` — поиск `key` в словаре `meta`, переданном в `extract(..., meta=...)` или `follow`/`paginate(..., meta=...)`.
- `T.index()` — индекс текущего элемента (с нуля) внутри `.map(...)`.

### Строки, URL, числа и JSON

> **Движки:** `stream` · `lite` · `scraper` · `json` | **Откат в `auto`:** остаётся на `stream`

Все операции безопасно передают `None` дальше без исключений.

- `T.strip()`, `T.lower()`, `T.upper()` — удаление пробелов по краям и преобразование регистра ASCII/Unicode.
- `T.replace(old: str, new: str)` — замена подстроки.
- `T.split(sep: str)`, `T.join(sep: str)` — разбиение строки или объединение списка строк.
- `T.regex(pattern: str, group: int = 0)` — первое совпадение регулярного выражения (или группа захвата; `None`, если совпадений нет).
- `T.regex_all(pattern: str, group: int = 0)` — список всех совпадений регулярного выражения.
- `T.int()`, `T.float()` — разбор целых чисел и чисел с плавающей точкой, включая символы валют и локальные разделители (`"$1,299.50"`, `"19,99 €"`, `"12 990 ₽"`, `"1.299,50"`). Вызывает ошибку извлечения с путём, если число отсутствует.
- `T.bool()` — приведение к `bool`.
- `T.url(base: Any = None)` — разрешение относительных URL по RFC 3986 относительно явного `base`, `meta["base_url"]` или `<base href>`.
- `T.parse_json()` — разбор строки JSON; ошибки прерывают извлечение с указанием пути поля.
- `T.parse_html(schema, *, fragment=None)` — разбор HTML-фрагмента из строки (`iframe[srcdoc]`, HTML внутри JSON) с опциональным контекстом HTML5 (`"tr"`, `"select"`, `"svg"`, ...).
- `T.js_json(var: str | None = None)` — извлечение JSON-объекта или массива из JS-присваиваний или строк `JSON.parse("...")`.
- `T.js_call(name: str | None = None, *, arg: int | None = None, strict: bool = False)` / `.arg(index: int, *, strict: bool | None = None)` — статический разбор литеральных аргументов встроенного JS-вызова без `eval` и браузера.
- `T.js_string(var: str | None = None, *, max_bytes: int | None = None)` — извлечение статических строковых литералов JS (отклоняет шаблонную интерполяцию `${...}`). При поиске присваивания пропускаются комментарии и строки. Перенос перед оператором продолжает выражение. Неоднозначный знак деления или регулярное выражение до присваивания вызывает ошибку.
- `T.base64_decode(*, encoding: str = "utf-8", urlsafe: bool = False, padding: bool | None = None, max_bytes: int | None = None, on_error: str = "raise")` — декодирование Base64 / Base64URL в текст (комбинируется с `.parse_html()` / `.parse_json()`).
- `T.parse_data_uri(*, encoding: str | None = None, verify_format: bool = False, max_bytes: int | None = None)` — разбор метаданных `data:` URI (RFC 2397) и бинарных размеров PNG/GIF/JPEG/WebP.
- `T.url_decode(mode: str = "url", *, encoding: str = "utf-8", max_bytes: int | None = None)`, `T.hex_decode(*, encoding: str = "utf-8", max_bytes: int | None = None)`, `T.decode_jwt_unverified(*, max_bytes: int | None = None)` (`verified: False`, без криптографической проверки подписи).

### Гибридный HTML и примитивы плоской разметки

- `T.meta_tags(prefixes=("og:", "twitter:"), *, values="auto")` — словарь `<meta property|name content>` с ключами в нижнем регистре. Передайте `prefixes=[]` для всех тегов. `values`: `"auto"`, `"first"` или `"list"`.
  > **Движки:** `stream` · `lite` · `scraper` | **Откат в `auto`:** остаётся на `stream` (останавливается на открывающем `<body>`)
- `T.json_ld(schema_type: str | None = None)` — список JSON-LD объектов из `<script type="application/ld+json">` (`@graph` и массивы разворачиваются; невалидные блоки пропускаются; `schema_type` сопоставляется с именами `@type` или URI `schema.org`).
  > **Движки:** `lite` · `scraper` | **Откат в `auto`:** переключается на DOM
- `T.sections(header: str, items: str | None = None)` — разбивает плоские дочерние элементы по `header` на `[{"header": str, "items": [str, ...]}]`.
  > **Движки:** `lite` · `scraper` | **Откат в `auto`:** переключается на DOM
- `T.group_by(header: str, items: str | None = None)` — группирует плоские соседние дочерние элементы, начиная с каждого `header`; должен сопровождаться `.map(...)`, контекстом которого является каждая группа.
  > **Движки:** `lite` · `scraper` | **Откат в `auto`:** переключается на DOM
- `T.kv(label: str, *, exact: bool = True)` — соседний элемент (`following-sibling::*[1]`) рядом с меткой в `th`/`dt`/`td`/`label`/`strong`/`b`/`span`/`div` (реализовано через XPath).
- `T.label(labels: str | Sequence[str], *, relation: str = "next", exact: bool = True, exclude: Sequence[str] | None = None)` — поиск значения по синонимам метки и структурной связи в DOM (`"next"`, `"row"`, `"dd"`, `"for"`) с исключением зачёркнутых элементов и негативных меток (DOM-движки).
- `T.repeated(*, min_items: int = 2, similarity: float = 0.6)` — автоматическое обнаружение медоида основной группы повторяющихся карточек без эталона (игнорируя header/nav/footer/рекламу).
  > **Движки:** `lite` · `scraper` | **Откат в `auto`:** переключается на DOM
- `T.visibility(mode: str = "static")` / `T.visible(mode: str = "static", *, include_unknown: bool = False)` — разделяет наличие узла в DOM и видимость элемента (`"static"` возвращает `"visible"`/`"hidden"`/`"unknown"` + `reason`; `"browser"` использует `meta["visibility"]` из `browser_visibility_script()`). Статический режим возвращает unknown при неразрешённых условных правилах CSS. Флаг interactive оценивает доступность для указателя с учётом наследования и переопределения pointer-events. Фокус клавиатуры и перекрытие другими элементами не проверяются.
  > **Движки:** `lite` · `scraper` | **Откат в `auto`:** переключается на DOM

### Коллекции, обработка null и логика

- `T.count()` — количество элементов (`stream` · `lite` · `scraper` · `json`).
- `T.exists()` — `True`, если значение не `None` и не пустое (`stream` · `lite` · `scraper` · `json`).
- `T.map(body, on_error: str | None = None)` — применяет `body` к каждому элементу (`on_error`: `None`/`"raise"`, `"skip"` или `"null"`).
  > **Движки:** верхнеуровневый `css(...).map(...)` работает в потоковом режиме, когда его тело использует потоково захватываемые выражения; вложенный `map` по DOM-узлам переключает `auto` на DOM.
- `T.flat_map(body)`, `T.filter(pred)` — выравнивает вложенные списки и фильтрует коллекции (списки значений работают в `stream`; списки узлов требуют DOM).
- `T.default(value)` — запасное значение, вычисляемое в текущем контексте, когда левая часть равна `None`.
- `T.required()` — вызывает ошибку извлечения, если левая часть равна `None`.
- `T.non_empty()` — превращает пустую/пробельную строку, пустой список или пустой словарь в `None`.
- `T.coalesce(*alternatives)` — первое не-`None` выражение.
- `T.eq(other)` (`==`), `T.ne(other)` (`!=`), `T.contains(other)`, `T.startswith(other)`, `T.endswith(other)`.
- `T.not_()` (`~`), `T.and_(other)` (`&`), `T.or_(other)` (`|`), `T.if_(cond, then, otherwise=None)`.

### Подзапросы и пагинация (`follow`, `paginate`)

> **Движки:** `lite` · `scraper` · `json` | **Откат в `auto`:** переключается на DOM

- `follow(request, schema, meta=None, *, format=None, on_error="raise")` / `T.follow(...)` — формирует запрос на загрузку другого документа. `request` — это выражение-словарь (`{"url": ..., "headers": ...}`) или сокращение в виде выражения URL. Драйверы вызывают `fetch(**request)`. Если `request` или `url` равны `None`, загрузка не выполняется, а результатом будет `None`. Передаёт `"url"` как `meta["base_url"]` в дочерний запуск. Задайте `on_error="null"`, чтобы сохранять ошибки и возвращать `None` (подменяемое через `.default(...)`).
- `paginate(items, next, *, max_pages=None, max_items=None, meta=None, unique_by=None, keep="first", on_error="raise")` / `T.paginate(...)` — проходит цепочку страниц и объединяет `items`:
  - `items`: выражение, возвращающее `list` (или `None` -> `[]`) на начальной и каждой загруженной странице;
  - `next`: строка URL или выражение-словарь запроса для `fetch(**next)`; останавливается до загрузки при `None`, пустой строке, `"#"`, `javascript:...`, `"url": None` или обнаружении цикла;
  - `max_pages >= 1`: ограничение страниц с учётом начальной (защитный лимит по умолчанию без него: 10 000 страниц); `max_items >= 1`: ограничение элементов;
  - Наследует родительский `meta`, обновляет `meta["base_url"]` на каждой странице и применяет последующие операции (`.count()`, `.slice(...)` и др.) к итоговому объединённому списку.

---

## Классы `Plan`, `Session`, `Detailed`, `RepairResult`, `EngineInfo`

### `Plan`

- Свойства:
  - `plan.ir -> dict` — скомпилированный словарь IR;
  - `plan.engine -> str` — фактически выбранный движок (`"stream"`, `"lite"`, `"scraper"`, `"json"`).
- Сериализация и загрузка:
  - `plan.to_json(indent=None) -> str`, `plan.to_yaml() -> str` (требует `pyyaml`), `plan.to_python(name="schema") -> str`;
  - `Plan.from_ir(ir, backend="html", **kw)`, `Plan.from_json(text, ...)`, `Plan.from_yaml(text, ...)`, `Plan.from_file(path, ...)`.
- Отладка:
  - `plan.explain() -> str` — скомпилированный план выполнения, таблица селекторов, локальные оптимизации (peephole rewrites) и потоковая программа;
  - `plan.run_native(source) -> int` — парсит и извлекает данные без выделения Python-объектов (возвращает количество извлечённых значений).
- Синхронное извлечение:
  - `plan.extract(source, *, meta=None, fetch=None, repair=None, repair_batch=None) -> Any`
  - `plan.extract_detailed(source, *, meta=None, fetch=None, repair=None, repair_batch=None) -> Detailed`
  - `plan.extract_or_repair(source, repair=None, *, meta=None, fetch=None, repair_batch=None, validate_repair=None, contract=None, validation_samples=None, protect_fingerprints=False, on_reject="pre_repair", dedup_fetch=False) -> RepairResult`
    При восстановлении схемы ответы и исключения воспроизводятся в порядке вызовов. С `dedup_fetch=True` одинаковые запросы получают первый результат, включая таймаут, в пределах одного извлечения.
  - `plan.extract_batch(sources: Iterable, *, threads: int | None = None, errors: str = "raise")` — пакетное выполнение на Rayon с освобождением GIL (`errors="collect"` возвращает `(results, failures)`).
  - `plan.extract_many(sources: Iterable) -> list` — сокращение для `extract_batch` с `errors="raise"`.
- Асинхронное извлечение:
  - `await plan.aextract(source, *, meta=None, fetch=None, repair=None, repair_batch=None) -> Any`
  - `await plan.aextract_detailed(...) -> Detailed`
  - `await plan.astart(source, *, meta=None) -> Session`
- `Session` и восстановление селекторов:
  - `plan.start(source, *, meta=None) -> Session`
  - `plan.with_selectors(mapping: dict[str, str]) -> Plan` — копия с переписанными CSS-селекторами `adaptive` (очищает старые отпечатки для переписанных ключей в памяти и `adaptive_store`; выбрасывает `KeyError` для неизвестных ключей).
  - `plan.repair_request(source, *, meta=None, max_chars=20000) -> dict | None` — офлайн-данные для восстановления (или `None`, если промахов не было).
  - `plan.export_adaptive_store() -> str` — сериализует адаптивные отпечатки в JSON.
  - `plan.import_adaptive_store(state: str) -> int` — объединяет отпечатки из JSON; возвращает количество загруженных записей.

### `Session`

- `sess.requests() -> list[dict]` — ожидающие запросы `"fetch"` и `"repair"`.
- `sess.repair_batches() -> list[dict]` — запросы на восстановление, сгруппированные по общему скелету контейнера.
- `sess.pending() -> list[dict]` / `sess.repairs() -> list[dict]`.
- `sess.done -> bool` — `True`, когда не осталось запросов на загрузку (восстановление опционально).
- `sess.overrides -> dict[str, str]` — селекторы, переданные при восстановлении в этой сессии.
- `sess.resume(answers)` / `await sess.aresume(answers)` — передать `(id, document)`, `(id, {key: css})` или `(id, None)`.
- `sess.fail(failures)` — передать ошибки загрузок `(id, message)`, чтобы сработали настроенные обработчики `on_error` (`"null"` / `"stop"`).
- `sess.result() -> Any` / `sess.detailed() -> Detailed`.
- `crawl(seeds, schema, *, fetch, ..., sort_query=True)` / `await acrawl(..., sort_query=True)` — обходчик в ширину с канонизацией URL (`sort_query=False` сохраняет исходный порядок параметров query-строки).

### `Detailed`, `RepairResult`, `EngineInfo`

- `Detailed(data, errors, misses, repairs)` — замороженный dataclass, возвращаемый `extract_detailed`, `aextract_detailed` и `Session.detailed()`.
- `RepairResult(data, plan, repaired, errors, misses)` — замороженный dataclass, возвращаемый `extract_or_repair`.
- `EngineInfo(name, kind, xpath, description)` — замороженный dataclass, возвращаемый `engines()`.

---

## Утилиты: `oxide_parse.migrate` и `oxide_parse.prompts`

- `migrate.from_crawl4ai(strategy, *, kind=None, wrap=None) -> dict` — `JsonCssExtractionStrategy` / `JsonXPathExtractionStrategy` из Crawl4AI -> IR.
- `migrate.from_crawl4ai_code(strategy, *, kind=None, wrap=None, name="schema") -> str` — то же самое в виде исходного кода Python.
- `migrate.from_selector_map(mapping, *, strip=True) -> dict` — плоская карта селекторов Scrapy/Parsel -> IR.
- `migrate.from_selector_map_code(mapping, *, strip=True, name="schema") -> str` — то же самое в виде исходного кода Python.
- `migrate.MigrationError(ValueError)` — ошибка неподдерживаемой конструкции с путём к полю.
- `prompts.generate_prompt() -> str` — системный промпт для генерации схемы из HTML.
- `prompts.migrate_prompt(source="bs4") -> str` — системный промпт для миграции из `"bs4"`, `"crawl4ai"`, `"scrapy"`, `"selectolax"` или `"lxml"`.
- `prompts.sources() -> list[str]` — поддерживаемые источники промптов миграции.
- `prompts.variant_onboarding_prompt(kind="css") -> str` / `prompts.build_variant_onboarding_prompt(samples, *, fields=None, query=None, kind="css", distill_html=False, max_chars=40000) -> str` — промпты для подключения нового взаимоисключающего варианта шаблона (`match` + `ir`, без `follow`/`paginate`, с отказом `insufficient_evidence`).

## Устойчивость и маршрутизация (`oxide_parse.resilience` / `oxide_parse.routing`)

Проверка контрактов без сетевого ввода-вывода, классификация страниц, маршрутизация нескольких шаблонов, версионный реестр схем, контроль дрейфа и изолированный ремонт:

- `FieldSpec(type="any", required=False, required_if=None, min_length=None, max_length=None, minimum=None, maximum=None, pattern=None, unique=False, min_coverage=None)`
- `DataContract(kind="list", fields={}, constraints=(), min_records=1, unique_key=None, min_complete_ratio=None)` / `DataContract.from_dict(spec)`
- `ContractViolationError(ValueError)` — выбрасывается в режиме `on_violation="raise"` / `on_reject="raise"` (`.report`, `.detailed`).
- `evaluate_contract(contract, result, *, list_field=None, expected_count=None, expected_records=None, id_key="id") -> ContractReport`
- `classify_document(html, *, expected_template=None) -> PageClassification` — различает `"content"`, `"auth_wall"`, `"challenge_stub"`, `"incomplete_shell"` и `"empty_results"`.
- `template_fingerprint(html, *, url=None) -> dict` — структурная сигнатура шаблона и тип раскладки (`"desktop"` / `"mobile"`).
- `compare_schemas(current_ir, candidate_ir, corpus, *, contract=None, backend="lite") -> dict` — выявляет регрессии на корпусе страниц.
- `generate_schema(samples, *, generate_fn, validation_samples=(), query=None, contract=None, expected_fields=None, output="ir", max_attempts=3, candidates=1, backend="lite", min_field_coverage=0.95, min_complete_ratio=0.95) -> GenerationResult`
- `SmartPlan(schema, *, backend="lite", contract=None, repair=None, repair_batch=None, validation_samples=(), protect_fingerprints=True, on_violation="null", dedup_fetch=False, adaptive_store=None, diagnostic_schema=None)` — `.diagnose(html, *, schema=None, meta=None) -> DiagnosticReport` и `.inspect(html, *, mode="normal"|"diagnose", ...) -> DiagnosticReport`.
- `DiagnosticReport` — замороженный результат диагностической проверки (`classification`, `decision`, `data`, `diagnostic_data`, `contract_report`, `allow_training`, `errors`, `misses`).
- `browser_visibility_script() -> str` — компактный JS-скрипт, возвращающий снимки видимости `getComputedStyle` для `T.visibility("browser")` / `T.visible("browser")`.
- `TemplateMatchSpec(root_css=None, required_css=(), forbidden_css=(), min_roots=1, max_roots=1, active_css=None, task="default", url_pattern=None)` — правила структурного распознавания одного варианта шаблона.
- `StructuredSourceSpec.json_ld_product(name="ld", *, sku_path="sku", price_path="offers.price", extra_fields=None, resolve_refs=True, task="default")` — спецификация структурированного источника (например, JSON-LD) с перекрёстной сверкой против DOM.
- `TemplateVariant(name, schema_or_ir, match, *, contract=None, contract_version=1, adaptive_state=None)` / `derive_match_spec_from_ir(ir, *, task="default")`
- `TemplateRouter(variants, *, structured_sources=(), contract=None, backend="lite", classify_pages=True, empty_ok_tasks=("search",), identity_fields=("sku",), reconcile_fields=None, coerce_scalars=True)` — `.probe(html, *, url="", task=None)`, `.route(...) -> RouteDecision`, `.route_items(...) -> CatalogRouteResult` и `TemplateRouteError` (`RouteDecision.as_tuple() -> (status, data)`).
  При включённой классификации `route_items()` проверяет страницу до разбиения на карточки. Поле `page_status` указывает на форму входа, проверочную страницу, незагруженную оболочку или пустую выдачу. Для объектных схем маршрутизатор сверяет доступные локально поля со структурированными источниками до вызова `follow` или `paginate`. Поля, зависящие от ответа, проверяются после его получения. Для сравнения числовых строк с числами укажите числовой тип в контракте.
- `SchemaRegistry(root, *, resolve_mode="legacy")` — `.register(..., match=None)`, `.get_active(domain, template)`, `.list_active(domain, *, task=None)`, `.rollback(...)`, `.resolve(..., mode=None, task=None)`, `.register_structured_source(...)`, `.route(...)`, `.route_items(...)`, `.onboard_variant(...) -> VariantOnboardingResult`.
- `DriftDetector(*, max_coverage_drop=0.10, min_count_ratio=0.5, max_median_shift=0.5)` — `.observe(records)` / `.check(records, *, contract=None) -> DriftReport`
- `mutate_html(html, mutation, **kwargs) -> str` — детерминированный мутатор DOM для тестов устойчивости (`rename_class`, `remove_class`, `change_id`, `add_wrapper`, `remove_wrapper`, `shuffle_children`, `insert_ad`, `add_struck_price`, `swap_tag`, `hash_classes`, `change_locale_price`, `mobile_layout`, `incomplete_shell`, `auth_wall`, `empty_results`).
