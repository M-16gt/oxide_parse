# Стандарт сообщений коммитов

[English](../../architecture/commit_standard.md) | Русский

Каждый коммит в `oxide_parse` должен документировать, **что** изменилось, **как** это было реализовано, **где** был затронут каждый слой и **как** это было проверено. Следуйте этой спецификации для всех изменений в `main` и pull request'ах.

## Язык, кодировка и атомарность

- Кодируйте сообщения коммитов в UTF-8 простым английским языком в повелительном наклонении.
- Сохраняйте одно логическое изменение на коммит: не смешивайте несвязанные чистки или правки форматирования с функциональными исправлениями.
- Всякий раз, когда изменение затрагивает операции IR, сигнатуры Python или поведение, документированное для пользователей, включайте синхронизированную схему IR (`python/oxide_parse/ir.schema.json`), стабы типов (`python/oxide_parse/_core.pyi`), LLM-пакеты (`llms.txt`, `llms-full.txt`) и документацию EN/RU в тот же коммит.

## Структура коммита (куда помещать каждую деталь)

Каждый нетривиальный коммит использует следующую трёхблочную структуру, разделённую пустыми строками:

```text
<type>(<scope>): <повелительное резюме до 72 символов>

Why:
<1–3 предложения с указанием первопричины, нарушенного инварианта или потребности пользователя>

Changes:
- <слой/путь>: <точное изменение поведения, API, IR или движка>
- <слой/путь>: <точное изменение поведения, API, IR или движка>

Verification:
- <точные выполненные команды тестов/проверок и количество пройденных тестов>
- <набор бенчмарков, базовый SHA, ОС/раннер, медиана и 95% ДИ при затрагивании горячих путей>

Refs: #<номер-issue-или-пункта-аудита>
Breaking-Change: <заметка по миграции до -> после при изменении совместимости>
```

## Правила заголовка: тип, область и тема

Формат: `<type>(<scope>): <summary>` (или `Release oxide-parse <version>` для коммитов обновления версии/релиза).

### Допустимые значения `<type>`

| Тип | Когда использовать |
|---|---|
| `feat` | Новая операция DSL, узел IR, опция CLI, Python API или возможность движка |
| `fix` | Исправление бага, восстанавливающее паритет HTML5/CSS/XPath, пути ошибок, безопасность или инварианты |
| `perf` | Оптимизация, улучшающая пропускную способность, задержки, аллокации или потребление памяти |
| `refactor` | Внутренняя реструктуризация без изменения внешнего поведения или семантики IR |
| `docs` | Документация, руководства, списки изменений, промпты или обновления зеркал EN/RU |
| `test` | Модульные, интеграционные, property-, fuzz- или conformance-тесты без изменений продакшен-кода |
| `bench` | Инструментарий бенчмарков, обновления корпуса или сохранённые отчёты измерений |
| `build` | Манифесты Cargo, зависимости, настройки maturin, lock-файлы или упаковка |
| `ci` | Рабочие процессы GitHub Actions, пороги регрессии или автоматизация релизов |
| `chore` | Задачи обслуживания (gitignore, конфигурация pre-commit, вспомогательные скрипты) |
| `release` | Синхронизированное обновление версий и метаданных релиза |

### Допустимые значения `<scope>`

Используйте область (`scope`), соответствующую основному слою репозитория (или пару через косую черту, например `lite/stream` или `ir/dsl`, когда одно логическое изменение охватывает два тесно связанных слоя):

| Область | Слой репозитория |
|---|---|
| `core` | Сквозные изменения ядра Rust в `crates/core/src/` |
| `tokenizer` | Токенизатор HTML/XML и декодер сущностей (`markup/tokenizer.rs`, `markup/entities.rs`) |
| `events` | Конечный автомат построителя дерева и поток событий (`markup/events.rs`, `markup/arena.rs`) |
| `css` | Парсер, компилятор и матчеры CSS-селекторов (`markup/css.rs`) |
| `xpath` | Парсер и вычислитель XPath 1.0 (`crates/core/src/xpath/`) |
| `lite` | Арена-движок DOM (`engines/lite.rs`) |
| `stream` | Однопроходный потоковый движок (`engines/stream.rs`) |
| `scraper` | DOM-движок `html5ever` / `scraper` (`engines/scraper.rs`) |
| `xml` | Арена-движок XML DOM (`engines/xml.rs`) |
| `json` | Движок данных JSON (`engines/json.rs`) |
| `adaptive` | Снятие отпечатков, оценка сходства, перепривязка списков, хранение состояния (`adaptive.rs`) |
| `exec` | Обобщённый исполнитель, конечный автомат `Session`, откат починки (`exec.rs`) |
| `ir` | AST `Expr` / `Op`, кодеки JSON/YAML, оптимизатор `plan.rs`, `ir_spec.py` |
| `py` | Нативные привязки PyO3 и стабы `_core.pyi` (`crates/py/src/`) |
| `dsl` | Python `T` DSL, `Plan`, `migrate`, `formats`, `crawl` (`python/oxide_parse/`) |
| `cli` | Команды и флаги CLI `oxide-parse` (`python/oxide_parse/__main__.py`) |
| `migrate` | Вспомогательные функции миграции из Crawl4AI / карт селекторов / промптов (`migrate.py`) |
| `prompts` | Встроенные промпты для LLM (`prompts.py`, `docs/ai/`) |
| `fuzz` | Цели `cargo-fuzz` и наборы `proptest` (`fuzz/`, `tests/proptest_engines.rs`) |
| `conformance` | Наборы и раннеры соответствия стандартам `html5lib`, `cascadia`, `Sizzle`, `libxml2` |
| `bench` | Харнессы Criterion / `suite_v7` и генераторы отчётов |
| `docs` | Документация Markdown на английском и русском, `llms.txt`, `llms-full.txt` |
| `ci` | Рабочие процессы в `.github/workflows/` |
| `release` | Версии пакета, workflow PyPI, `CHANGELOG` |

### Правила строки темы

1. Максимальная длина: **72 символа** для всей строки заголовка.
2. Начинайте `<summary>` со строчного английского глагола в повелительном наклонении настоящего времени (`add`, `fix`, `preserve`, `reject`, `optimize`, никогда `added`, `fixes`, `updating`).
3. Не заканчивайте тему точкой (`.`).
4. Указывайте конкретное изменённое поведение; отклоняйте расплывчатые темы вроде `fix bug`, `update docs`, `wip` или `misc changes`.

## Правила тела коммита: что и как описывать

Переносите строки тела на 100 символах (кроме дословных команд, URL, путей или табличных данных). Оставляйте одну пустую строку после темы и между `Why:`, `Changes:`, `Verification:` и нижними метаданными.

### 1. `Why:`

Изложите в 1–3 предложениях, *почему* существует это изменение:
- Назовите симптом бага, правило спецификации (HTML5, CSS Selectors, XPath 1.0), нарушение паритета (`lite` против `stream` против `scraper`), пункт аудита или требование пользователя.
- Может быть опущен только для самоочевидных однофайловых исправлений опечаток в `docs` или `chore`.

### 2. `Changes:`

Напишите по одному пункту `- <где>: <что изменилось>` на каждую изменённую подсистему или группу файлов:
- **IR и DSL (`ir.rs`, `ir_spec.py`, `expr.py`, `decompile.py`, `ir.schema.json`)**: перечислите добавленные/обновлённые варианты `Op`, аргументы, значения по умолчанию и перегенерацию схемы.
- **Движки и паритет (`stream`, `lite`, `scraper`, `xml`, `json`, `auto`)**: укажите, какие движки затронуты, меняется ли возможность потокового выполнения и когда `auto` повышает уровень или откатывается.
- **Публичный Python API, стабы и CLI (`crates/py`, `_core.pyi`, `plan.py`, `__main__.py`)**: назовите новые параметры, значения по умолчанию, предупреждения, исключения или флаги CLI.
- **Документация и сгенерированные артефакты (`docs/`, `docs/ru/`, `benchmarks/`, `llms.txt`)**: подтвердите, что зеркала EN и RU, ссылки и исполняемые примеры документации обновлены вместе.

### 3. `Verification:`

Перечислите точные проверки, выполненные **после финальной правки**, и приведите наблюдавшиеся счётчики прохождения:
- Модульные, интеграционные тесты Rust и проверки с изолированными фичами (`cargo test -p oxide_parse-core --locked --features full`, `cargo check --no-default-features --features ...`).
- Проверки типов Python, проверки расхождения схемы и pytest (`mypy python/oxide_parse`, `python scripts/gen_ir_schema.py --check`, `python scripts/build_llms_txt.py --check`, `pytest -q`).
- **Изменения производительности на горячем пути** (любая правка `tokenizer`, `events`, `css`, `lite`, `stream`, `exec` или пакетных циклов `crates/py`): укажите набор бенчмарков (`engines` Criterion или `suite_v7`), базовый SHA эталонного коммита, ОС/раннер, медианные значения времени и 95%-й доверительный интервал относительно порога `+15%` в CI.

## Правила нижних метаданных (Footer)

Размещайте трейлеры после пустой строки внизу в формате `Key: value`:
- `Refs: #123` / `Closes: #123` — связанный номер issue, PR в GitHub или пункта аудита.
- `Co-authored-by: Name <email>` — при парной работе или указании соавтора.
- `Breaking-Change: <description>` — **обязательно** всякий раз, когда публичный Python API, флаги/коды возврата CLI, совместимость адаптивного хранилища или сериализованные форматы IR нарушают обратную совместимость (объясните путь миграции).

## Полные примеры (хорошо vs плохо)

### Хорошо: функция, затрагивающая IR, ядро Rust, Python DSL и документацию

```text
feat(ir/dsl): add T.comments() and T.doctype() across engines

Why:
HTML pages often embed structured markers or build metadata in comments and
document type declarations that the tokenizer previously discarded.

Changes:
- crates/core/src/markup/: collect comment spans and doctype lazily in
  tokenizer/arena without adding work to the default stream hot path.
- crates/core/src/engines/: implement Dom::comments, Dom::doc_comments, and
  Dom::doctype on lite, scraper, xml, and specialized stream pipelines.
- crates/core/src/ir.rs & python/oxide_parse/: add Op::Comments and
  Op::Doctype, T.comments(deep=...), T.doctype(), decompile(), and schema.
- docs/ & docs/ru/: document new primitives and verify parity examples.

Verification:
- cargo test -p oxide_parse-core --locked --features full (123 passed)
- python -m pytest -m "not live_llm" -q (1733 passed, 86 skipped, 12 xfailed)
- cargo bench -p oxide_parse-core --features full --bench engines -- --quick

Refs: #8
```

### Хорошо: исправление ошибки

```text
fix(tokenizer): stop abrupt comments from swallowing trailing markup

Why:
Abrupt comments (`<!-->` and `<!--->`) skipped forward to the next `-->` and
consumed valid elements later in the document on lite and stream.

Changes:
- crates/core/src/markup/tokenizer.rs: handle short-closed comments inside
  skip_comment without scanning past the closing `>`.
- crates/core/tests/engines.rs: add regression test for `<!-->` and `<!--->`.

Verification:
- cargo test -p oxide_parse-core --locked --features full (123 passed)
```

### Хорошо: оптимизация производительности

```text
perf(lite/stream): skip unused attribute scans in hot path

Why:
Running all compiled selectors on every open tag wasted CPU on documents where
selectors only inspect tag names or already-finished single captures.

Changes:
- crates/core/src/engines/stream.rs: gate attribute extraction behind
  per-selector epoch memoization and need flags.

Verification:
- Baseline: ad49ab9 (ubuntu-22.04 and macos-15 Criterion runners)
- cargo bench -p oxide_parse-core --features full --bench engines: within +15% gate
- cargo test -p oxide_parse-core --locked --features full (123 passed)
```

### Плохо vs исправлено

```text
# ПЛОХО: расплывчатая тема, нет слоёв, нет причины, нет проверки
fix bug in parser

# ХОРОШО: явные type/scope, причина, точные файлы/поведение, наблюдавшийся прогон тестов
fix(events): preserve implicit body boundary for stray end tags
```

## Чек-лист проверки перед коммитом

Перед выполнением `git commit` проверьте:
1. В `crates/core/src/` и `crates/py/src/` нет нетестовых вызовов `.unwrap()`, `.expect(`, `panic!(` или `unreachable!(`.
2. Версии совпадают в `pyproject.toml`, `crates/core/Cargo.toml`, `crates/py/Cargo.toml`, `Cargo.lock`, `python/oxide_parse/__init__.py` и `docs/architecture/publishing.md` (+ `docs/ru/architecture/publishing.md`).
3. Проходят проверки `python scripts/gen_ir_schema.py --check` и `python scripts/build_llms_txt.py --check`.
4. Проходят `mypy python/oxide_parse`, `pytest -q` и `cargo test -p oxide_parse-core --locked --features full`.
5. У каждого изменённого английского документа есть актуальное зеркало 1:1 на русском языке в `docs/ru/` (или `*.ru.md`), а отчёты бенчмарков существуют в обоих вариантах: `<NAME>.md` и `<NAME>.ru.md`.
