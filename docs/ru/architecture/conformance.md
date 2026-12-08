# Тестирование соответствия стандартам для `lite` и `stream`

Набор тестов соответствия добавлен в версии v7.3. Исходники движков проверяются на соответствие эталонным ожиданиям из upstream без изменения тестовых фикстур. Расхождения остаются явными падениями тестов и попадают в отчёт о соответствии; ненулевой код возврата при наличии несовпадений является ожидаемым.

## Запуск набора тестов

```powershell
uv sync --extra test --extra bench

# Однократная загрузка зафиксированных upstream-фикстур
uv run python scripts/fetch_conformance_suites.py

# Автономная проверка хэшей и генерация JSON
uv run python scripts/fetch_conformance_suites.py --offline

$env:CONFORMANCE_REPORT_DIR = "$PWD/benchmarks/conformance-local"
cargo test -p oxide_parse-core --features full --test conformance -- --nocapture
uv run --extra test pytest tests/test_conformance.py -q --tb=short

# Реальная страница спецификации WHATWG HTML. Первый запуск скачивает и кэширует её
uv run --extra bench python benches/stress_whatwg_slickspeed.py --repeat 3 --output benchmarks/conformance-local/stress.json

# Запуск только из кэша (офлайн)
uv run --extra bench python benches/stress_whatwg_slickspeed.py --offline --repeat 3 --output benchmarks/conformance-local/stress.json
```

Запустите `pytest` после стресс-скрипта, чтобы включить тайминги стресс-теста в `REPORT.md`. Чтобы воспроизвести отдельный кейс, передайте его параметризованный ID из отчёта:

```powershell
uv run --extra test pytest 'tests/test_conformance.py::test_xpath_lxml[libxml2/functions:35-lite]' -vv
```

Без `CONFORMANCE_REPORT_DIR` Rust и Python записывают отчёты в `target/conformance`. Используйте отдельный каталог для каждого полного прогона; частичные запуски pytest обновляют только записи Python для выполненных тестов.

## Источники фикстур

`tests/fixtures/conformance/external_suites.json` хранит сконвертированные тест-кейсы вместе с URL источников, ревизиями и хэшами SHA-256. Исходные файлы и лицензии находятся в соседних подкаталогах. Загрузчик никогда не исполняет внешний код на Go или TypeScript, отклоняет некорректные или пустые загрузки без перезаписи существующих фикстур и проверяет хэши файлов в офлайн-режиме. И `pytest`, и `cargo` выполняются полностью офлайн.

| Источник | Включённое подмножество | Кейсов |
|---|---|---:|
| html5lib-tests | `tree-construction/tests1`, `tests2`, `tables01`, `scriptdata01`, `entities01` | 295 |
| html5lib-tests | `tokenizer/test1`, `entities`, `numericEntities` | 485 |
| andybalholm/cascadia | Полная таблица `selectorTests` из `selector_test.go` | 114 |
| fb55/css-select | Неизменяемые тесты Sizzle с контекстом документа | 15 |
| GNOME/libxml2 | `XPath/expr/base`, `floats`, `functions`, `strings` | 171 |
| Локальные кейсы | Пути, оси, объединения и функции XPath с оракулом `lxml` | 18 |

Ревизия `html5lib-tests` зафиксирована до переноса `tree-construction` в WPT. Динамические тесты Sizzle, изменяющие DOM или требующие JS-контекста, исключены, как и NWMatcher/Qwery и WPT `domxpath`. `libxml2/test/XPath/docs/simple` и `tests/simplebase` выполняются на `backend="xml"` против `lxml.etree.XML` вместе со статическими WPT CSS Selectors Level 4, тестами фрагментного контекста (`fragment`), режима `scripting` и проверками прикладных кейсов в headless Edge CDP (`tests/test_applied_cases_gaps.py`).

## Что проверяется

- **Rust (`tests/conformance.rs`)**: проверяет четыре встроенных дерева, CSS, XPath, внешние фикстуры токенизатора и построение дерева (включая любые дополнительные `.dat`-файлы в `html5lib-tests/tree-construction`). `native_selector_capabilities.json` фиксирует вывод `Selector::stream_unsupported()`.
- **Python (`tests/test_conformance.py`)**: проверяет `lite == stream` на всех 295 HTML-входах и 10 сложных локальных документах (количества, текст, атрибуты, списки, а также внешние CSS-селекторы), сравнивает `lite` со `scraper` и проверяет совпадение `auto` со `scraper` (`html5lib_auto_oracle`) на всех самостоятельных кейсах `html5lib`, переключаясь со `stream` на `scraper` всякий раз, когда `Events::needs_dom_reparent` обнаруживает межблочное несовпадение вложенности элементов форматирования или постороннее содержимое таблиц.
- **Проверки upstream CSS**: сравнивают `lite` с ожидаемым в upstream количеством совпадений, плюс дифференциальное сравнение со `scraper` (само по себе сравнение `lite` и `scraper` не определяет корректность; ожидания upstream записаны в JSON).
- **Проверки XPath**: сравнивают оба DOM-движка (`lite` и `scraper`) с `lxml`. Ненулевые конечные числа с плавающей точкой допускают относительную погрешность `1e-14`; отрицательный ноль, строки и типы проверяются явно, а `NaN`/`Infinity` сериализуются через явные маркеры `nonfinite` вместо невалидного JSON.

## Область охвата и оговорки

`PASS`, `FAIL`, `ERROR`, `UNSUPPORTED` и `KNOWN_DIFFERENCE` учитываются раздельно. В `REPORT.md` столбец доли прохождения отображает строгое `PASS / (PASS + FAIL + ERROR)` наряду с долей `KNOWN_DIFFERENCE` от `(PASS + FAIL + ERROR + KNOWN_DIFFERENCE)` — единого порога, скрывающего отдельные падения, нет.

Проекции дерева прозрачно отбрасывают обёрточные контейнеры `html`/`head`/`body`, комментарии и doctype, сохраняя все остальные элементы, атрибуты и текст; смежные текстовые узлы арены склеиваются исключительно в дампере тестов формата html5lib.

Токенизатор не экспортирует токены `Comment`/`DOCTYPE` или позиции ошибок разбора, поэтому они исключены. Неначальные исходные состояния токенизатора и кейсы с двойным экранированием UTF-16 требуют отдельных адаптеров и помечены как `UNSUPPORTED`.

Исключения CSS отслеживаются в `UNSUPPORTED_CSS`. Проверки `stream` обращаются к `Selector::stream_unsupported()`. Непредвиденные ошибки компиляции или времени выполнения никогда не подавляются (например, CSS-комментарии внутри в остальном поддерживаемого селектора остаются ошибкой теста).

### Матрица поддержки CSS-селекторов

| Категория | Статус | Селекторы / расширения | Примечания |
|---|---|---|---|
| Стандартный CSS3/4 | Поддерживается (`lite`, `scraper`, только вперёд в `stream`) | Тег, `*`, `#id`, `.class`, `[attr]`, `[attr=v]`, `[attr~=v]`, `[attr\|=v]`, `[attr^=v]`, `[attr$=v]`, `[attr*=v]` (`i`/`s`), комбинаторы (` `, `>`, `+`, `~`), `:root`, `:scope`, `:empty`, `:first-child`, `:last-child`, `:only-child`, `:first-of-type`, `:last-of-type`, `:only-of-type`, `:nth-child`, `:nth-last-child`, `:nth-of-type`, `:nth-last-of-type`, `:not(...)`, `:is(...)`, `:where(...)`, `:has(...)`, `:any-link`, `:link`, `:checked`, `:disabled`, `:enabled`, `:lang(...)` | `stream` отклоняет селекторы с просмотром вперёд / соседей (`+`, `~`, `:has`, `:last-*`, `:only-*`, `:nth-last-*`, `:empty`, `:parent`, `:contains*`, `:matches*`) |
| Расширения для скрейпинга / jQuery / Cascadia | Поддерживается (`lite`, DOM) | `:contains(...)`, `:containsOwn(...)`, `:haschild(...)`, `:matches(regex)`, `:matchesOwn(regex)`, `[attr!=v]`, `[attr#=(regex)]`, `:input`, `:header`, `:button`, `:text`, `:selected`, `:parent` | `[attr!=v]` и `[attr#=(regex)]` работают также в `stream`; крейт `scraper` не реализует эти нестандартные расширения |
| Среда браузера / динамическое состояние | Не поддерживается (ошибка компиляции) | `:visited`, `:target`, `:hover`, `:active`, `:focus`, `:focus-visible`, `:focus-within`, `::before`, `::after`, `::first-line` | Нет живого состояния браузера, истории или боксов вёрстки; используйте `.text()` / `.attr()` вместо Scrapy `::text` / `::attr(...)` |

XPath 1.0 поддерживает все основные оси (`child`, `descendant`, `descendant-or-self`, `parent`, `ancestor`, `ancestor-or-self`, `self`, `following`, `following-sibling`, `preceding`, `preceding-sibling`, `attribute`, `namespace`), `id()`, `text()` и `comment()`. Числовые литералы в экспоненциальной записи по-прежнему исключены как расширение libxml2 вне XPath 1.0.

`markup/events.rs` реализует восстановление активных элементов форматирования (условие Ноева ковчега), закрытие на шаге 9 алгоритма агентства усыновления для строчных элементов и области видимости `<select>`/`<select in table>` при сохранении инварианта `lite == stream`. `KNOWN_DIFFERENCE` перечисляет явные ID тестов для оставшихся случаев переподчинения в DOM — `adoption agency` (`furthest_block`) и `foster parenting` в `lite`, слияния вторичных атрибутов `<html>` и различий неявного пустого `<head>`. Нерассмотренные расхождения падают до момента исследования.

## Стресс-тест (спецификация WHATWG HTML)

Запускает адаптированные селекторы SlickSpeed против реальной одностраничной спецификации WHATWG HTML. Каждый движок запускается в изолированном подпроцессе с таймаутом; недетерминированный вывод или несовпадения приводят к падению с ненулевым кодом возврата. Время импорта и компиляции схемы исключено из замеров; парсинг, извлечение и конструирование объектов Python включены (1 прогрев + 3 замеряемых повтора).
