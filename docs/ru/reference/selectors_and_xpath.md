# Поддержка CSS-селекторов и XPath 1.0

Матрица поддержки движками для `v0.9.0`. Источник истины: `crates/core/src/markup/css.rs` и `crates/core/src/xpath/`.

## CSS-селекторы

> **Движки:** `stream` и `lite` используют общий `markup/css.rs`; `scraper` опирается на крейты `selectors` / `scraper`.

| Конструкция | `stream` | `lite` | `scraper` | Примечания |
|---|---|---|---|---|
| Тег (`div`), `*`, `#id`, `.class` | да | да | да | |
| Списки селекторов `a, b` | да | да | да | |
| Потомок `a b` и прямой потомок `a > b` | да | да | да | |
| Соседние комбинаторы `a + b`, `a ~ b` | нет | да | да | `auto` переключается на DOM |
| Атрибуты `[a]`, `[a=v]`, `~=`, `\|=`, `^=`, `$=`, `*=`, флаги `i` и `s` | да | да | да | При дубликатах атрибутов побеждает первый |
| `:first-child`, `:nth-child(an+b \| odd \| even [of S])` | да | да | да | `of S` при сложной вложенности переключается на DOM |
| `:first-of-type`, `:nth-of-type(an+b \| odd \| even)` | да | да | да | |
| `:root` | да | да | да | |
| `:not(...)`, `:is(...)`, `:where(...)` | да | да | да | Прощающие списки в `:is`/`:where` отбрасывают невалидные ветки; лимит вложенности 32 |
| `:any-link`, `:checked`, `:disabled`, `:enabled`, `:required`, `:optional`, `:read-only`, `:read-write`, `:placeholder-shown`, `:default`, `:indeterminate` | да | да | частично | Состояния форм определяются по статическим HTML-атрибутам |
| `:last-child`, `:only-child`, `:nth-last-child(...)` | нет | да | да | `auto` переключается на DOM |
| `:last-of-type`, `:only-of-type`, `:nth-last-of-type(...)`, `:empty` | нет | да | да | `auto` переключается на DOM |
| `:has(...)` (включая относительные `> a`, `+ b`, `~ c`) | нет | да | да | `auto` переключается на DOM |
| `:contains("text")` / `:-soup-contains("text")` | нет | да | нет | Подстрока с учётом регистра. Не поддерживается в `scraper`; передайте `backend="lite"` |
| `:scope` (например, `:scope > .title`) | да | да | нет | Не поддерживается в `scraper`; `auto` и `html` выбирают `stream` или `lite` |
| Псевдоэлементы `::text`, `::attr(x)` | нет | нет | нет | Вызывайте `.text()` и `.attr("x")` в цепочке `T` вместо них |

Примечание о производительности `:contains(...)`: текст элемента-кандидата собирается при каждой проверке совпадения, поэтому избегайте `*:contains("...")` и привязывайтесь к тегу или классу (`li:contains("Sale")`).

Примечание о потоковом режиме: `stream` отслеживает только одиночные захваты верхнего уровня и `css(".card").map({...})`; вложенный `.map(...)` внутри другого `.map(...)` требует DOM-движок.

---

## XPath 1.0

> **Движки:** `lite` · `scraper` | **Откат в `auto`:** переключается на DOM (`scraper` или `lite`)

Реализован в `crates/core/src/xpath/` поверх общего трейта `Dom`, поэтому `lite` и `scraper` ведут себя одинаково. Предел вложенности выражений в парсере — 64 уровня.

### Оси

| Ось | Поддержка |
|---|---|
| `child`, `descendant`, `descendant-or-self` (`//`) | да |
| `parent` (`..`), `ancestor`, `ancestor-or-self`, `self` (`.`) | да |
| `following-sibling`, `preceding-sibling` | да |
| `attribute` (`@attr`, `@*`) | да |
| `following`, `preceding`, `namespace` | да (`lite`, `scraper`, `xml`) |

### Проверки узлов, операторы и функции

- **Проверки узлов:** имя тега, `*`, `text()`, `node()`, `comment()`, `processing-instruction()`.
- **Операторы:** `|`, `and`, `or`, `=`, `!=`, `<`, `<=`, `>`, `>=`, `+`, `-`, `*`, `div`, `mod`, унарный `-`.
- **Функции (29):**
  - узлы и позиции: `position()`, `last()`, `count()`, `name()`, `local-name()`, `lang()`;
  - логика и математика: `true()`, `false()`, `not()`, `boolean()`, `number()`, `sum()`, `floor()`, `ceiling()`, `round()`;
  - строки: `string()`, `string-length()`, `normalize-space()`, `lower-case()`, `upper-case()`, `contains()`, `starts-with()`, `ends-with()`, `substring()`, `substring-before()`, `substring-after()`, `concat()`, `translate()`, `matches()`.

### Типы возвращаемых значений и ограничения

Семантика соответствует соглашениям Parsel:
- Пути к элементам (`//div[@class="card"]`) возвращают набор узлов для `.text()`, `.attr()`, `.map(...)`.
- Пути, заканчивающиеся на `@attr` или `text()` (`//h1/text()`, `.//a/@href`), возвращают список строк (выберите одну с помощью `.first()` или `.at(0)`).
- Вызовы функций верхнего уровня (`count(//li)`, `string(//h1)`) возвращают число, строку или `bool`.

Ограничения:
1. Шаги `@attr` и `text()` допустимы только в качестве **конечного** шага пути.
2. В `backend="xml"` сопоставление элементов и атрибутов чувствительно к регистру, а пространства имён XML доступны через `local-name()`, `namespace-uri()` и `namespace::*`.
3. Передача `meta={"fragment": "<tag>"}` оборачивает фрагмент в указанный контейнер HTML5, а `meta={"scripting": True|False}` переключает режим парсинга `<noscript>`.
