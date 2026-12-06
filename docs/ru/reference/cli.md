# Справочник CLI (`oxide-parse`)

Установка пакета добавляет команду `oxide-parse` (также можно запускать через `python -m oxide_parse`).

Общие соглашения:
- Передайте `-` в любом месте, где ожидается входной HTML-файл, чтобы читать из `stdin`.
- `--out FILE` (`-o FILE`) записывает вывод в кодировке UTF-8 в файл вместо `stdout`.
- Ошибки выводятся одной краткой строкой в `stderr` с кодом возврата `1`.

## Команды

### `distill` — сжать HTML в компактный скелет для LLM или инспекции

```bash
oxide-parse distill page.html --max-chars 8000 -o skeleton.html
```

- `html` — путь к HTML-файлу или `-`.
- `--max-chars N` — максимум символов на выходе (по умолчанию `20000`).
- `--keep N` — сколько похожих соседних элементов сохранять до сворачивания (по умолчанию `2`).
- `--max-text N` — максимум символов текста, сохраняемых на один узел (по умолчанию `80`).
- Требует движок `lite` в нативной сборке.

### `markdown` — преобразовать HTML-документ или поддерево в Markdown

```bash
oxide-parse markdown page.html --selector article --without ".ad, .share"
```

- `html` — путь к HTML-файлу или `-`.
- `--selector SEL` — CSS-селектор целевого корневого элемента (по умолчанию `body`).
- `--without SEL` — CSS-селектор поддеревьев, которые нужно исключить.
- `--backend NAME` — имя движка (по умолчанию `html`).

### `run` — выполнить схему на локальном HTML-файле

```bash
oxide-parse run schema.py page.html --backend auto --explain
oxide-parse run schema.json page.html --format yaml
```

- `schema` — путь к `.json`, `.yaml`/`.yml`, `.toml` (IR) или `.py` (должен определять `schema` или `SCHEMA`; `.py`-файлы разбираются безопасным декларативным AST-загрузчиком, если не передан `--allow-exec`). Для Crawl4AI JSON с `baseSelector` выводится подсказка с отсылкой к `migrate`.
- `html` — путь к HTML-файлу или `-`.
- `--backend NAME` — `auto` (по умолчанию), `html`, `lite`, `scraper`, `stream`.
- `--explain` — вывести скомпилированный план и оптимизации в `stderr`.
- `--format json|yaml|toml` — формат вывода (по умолчанию `json`; `yaml` требует `oxide-parse[yaml]`).
- `--allow-exec` — разрешить выполнение произвольного кода Python при загрузке доверенной `.py`-схемы (также доступно в `validate` и `decompile`).
- Выводит `engine: <name>` в `stderr`.

### `validate` — проверить схему и вывести все ошибки

```bash
oxide-parse validate schema.json --backend auto
```

- `schema` — `.json`, `.yaml`/`.yml` или `.py`.
- `--backend NAME` — движок для проверки компиляции (по умолчанию `auto`).
- Выводит все проблемы в `stderr` (или `ok`, если схема валидна) и завершается с кодом `0` или `1`.

### `decompile` — преобразовать IR обратно в читаемый код Python DSL

```bash
oxide-parse decompile schema.json --out schema.py --name schema
```

- `schema` — `.json`, `.yaml`/`.yml` или `.py`.
- `--name IDENT` — имя целевой переменной в сгенерированном Python-коде (по умолчанию `schema`).

### `migrate` — преобразовать определения Crawl4AI или selector-map в `oxide_parse`

```bash
oxide-parse migrate strategy.json --from crawl4ai --format python -o schema.py
oxide-parse migrate selectors.json --from selector-map --format ir
```

- `file` — входной файл JSON или YAML.
- `--from crawl4ai|selector-map` — исходный формат схемы (обязательный).
- `--format ir|python|yaml` — формат вывода (по умолчанию `ir`).
- `--kind css|xpath` — переопределить тип селекторов Crawl4AI (по умолчанию определяется автоматически).
- `--wrap NAME` — обернуть корневой список Crawl4AI в `{"NAME": [...]}`.
- `--name IDENT` — имя переменной для `--format python` (по умолчанию `schema`).

### `prompt` — вывести системный промпт для написания или миграции схем

```bash
oxide-parse prompt generate
oxide-parse prompt migrate --from bs4
```

- `kind` — `generate` или `migrate`.
- `--from` — источник для миграции: `bs4` (по умолчанию), `crawl4ai`, `scrapy`, `selectolax`, `lxml`.

### `ir-schema` — вывести JSON Schema формата IR

```bash
oxide-parse ir-schema -o ir.schema.json
```

Выводит JSON Schema (Draft 2020-12), описывающую все узлы `Expr` и `Op`.

### `--version`

Вывести установленную версию `oxide-parse`.
