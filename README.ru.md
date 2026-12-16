# oxide_parse

[![PyPI](https://img.shields.io/badge/PyPI-0.9.1.10-blue)](https://pypi.org/project/oxide-parse/0.9.1.10/)
[![Документация](https://img.shields.io/badge/docs-GitHub%20Pages-teal)](https://m-16gt.github.io/oxide_parse/ru/)
[![CI](https://github.com/M-16gt/oxide_parse/actions/workflows/ci.yml/badge.svg)](https://github.com/M-16gt/oxide_parse/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[English](README.md) | Русский

Декларативный движок извлечения данных из HTML и JSON на Rust с Python API: вы описываете схему через `T`, компилируете её в сериализуемое в JSON промежуточное представление (IR) и выполняете за один потоковый проход или поверх DOM.

Три ключевых отличия:
- **Потоковый движок (`stream`) без построения DOM:** типовые схемы (каталоги, метаданные, встроенный JSON) выполняются за один проход по байтам, удерживая в памяти только стек открытых тегов и извлекаемые значения.
- **Схема как сериализуемое IR:** любой план можно сохранить в JSON или YAML (`to_json()`) и преобразовать обратно в обычный Python-код (`to_python()`).
- **`Session` с нулевым I/O:** ядро никогда не выполняет сетевых запросов и не обращается к LLM — оно возвращает URL-адреса (`follow`, `paginate`) и сломанные селекторы (`adaptive` + `repair_batch`) в ваш синхронный или асинхронный код.

## Установка

При переходе с ошибочно пронумерованных выпусков 9.x укажите точную версию, как показано ниже, и замените ограничения 9.x в файлах зависимостей.

```bash
python -m pip install "oxide-parse==0.9.1.10"
```

Из исходников (Rust 1.82+ и Python 3.9+):

```bash
uv sync && uv run maturin develop --release --features full
```

## Быстрый пример

```python
from oxide_parse import T, compile

html = """
<html><body>
  <h1>Laptops</h1>
  <script id="__NEXT_DATA__" type="application/json">{"currency": "USD"}</script>
  <div class="card"><h2>ThinkPad X1</h2><span class="price">$1,299.50</span></div>
  <div class="card"><h2>Broken</h2><span class="price">out of stock</span></div>
</body></html>
"""

schema = {
    "title": T.css("h1").text(),
    "currency": T.css("script#__NEXT_DATA__").text().parse_json()["currency"],
    "items": T.css(".card").map({
        "name": T.css("h2").text(),
        "price": T.css(".price").text().float(),
    }, on_error="skip"),
}

plan = compile(schema, backend="auto")
data = plan.extract_detailed(html)
print(plan.engine, data.data, data.errors, sep="\n")
```

```text
stream
{'title': 'Laptops', 'currency': 'USD', 'items': [{'name': 'ThinkPad X1', 'price': 1299.5}]}
[{'path': '$.items[1].price', 'message': 'float: no number in "out of stock"'}]
```

## Выбор движка

| `backend=` | Тип | Когда использовать | DOM | XPath | `:scope` | `adaptive` |
|---|---|---|---|---|---|---|
| `auto` | автоматический | почти всегда (`stream`, с откатом к DOM при необходимости) | по необходимости | да | да | да |
| `stream` | потоковый | каталоги, метаданные `<head>`, большие страницы | нет | нет | да | нет |
| `lite` | arena DOM | сложный CSS, `:contains()`, XPath, `distill()` | да | да | да | да |
| `scraper` | html5ever DOM | некорректный HTML, требующий точных правил дерева HTML5 | да | да | нет | да |
| `json` | данные | те же схемы поверх JSON-документов | нет | нет | нет | нет |
| `xml` | XML DOM | XML-документы и селекторы XPath | да | да | нет | нет |

## Ключевые возможности

**Гибридный HTML + JSON** (`__NEXT_DATA__`, состояние JS, JSON-LD, OpenGraph):

```python
hy_html = '<head><meta property="og:title" content="X1"></head><script id="s">window.__S__={"n":3}</script>'
hy_schema = {"og": T.meta_tags(values="first")["og:title"], "n": T.css("script#s").text().js_json("window.__S__")["n"]}
print(compile(hy_schema, backend="auto").extract(hy_html))
```

```text
{'og': 'X1', 'n': 3}
```

**Самовосстанавливающиеся селекторы и патчинг Python-кода** (`adaptive` + `extract_or_repair` + `to_python()`):

```python
p_adapt = compile({"price": T.css(".price", adaptive="price").text().float()})
p_adapt.extract('<div id="p1"><span class="price">$100</span></div>')
res = p_adapt.extract_or_repair('<section><div><strong class="cost">$95</strong></div></section>', repair=lambda _: {"price": ".cost"})
print(res.data, res.plan.to_python().splitlines()[-2].strip())
```

```text
{'price': 95.0} 'price': T.css('.cost', adaptive='price').text().float(),
```

**`follow` / `paginate` без I/O и Rayon `extract_batch` (GIL освобождается):**

```python
from oxide_parse import follow, paginate

pages = {"https://ex.test/1": "<b>42</b><a class='next' href='/2'>n</a>", "https://ex.test/2": "<b>9</b>"}
f_plan = compile({"vals": follow(T.css("a").attr("href").url(), paginate(T.css("b").map(T.text().int()), T.css("a.next").attr("href").url()))})
print(f_plan.extract('<a href="/1">x</a>', meta={"base_url": "https://ex.test"}, fetch=lambda url, **_: pages[url]))
print(compile({"n": T.css("b").text().int()}, backend="auto").extract_batch(["<b>1</b>", "<b>x</b>"], errors="collect"))
```

```text
{'vals': [42, 9]}
([{'n': 1}, None], [{'index': 1, 'message': 'extraction error at `$.n`: int: no number in "x"'}])
```

**Подготовка данных для LLM (`distill`, `markdown`) и детерминированная миграция без LLM:**

```python
from oxide_parse import distill, markdown, migrate

print(markdown("<article><h1>Title</h1><p class='ad'>Ad</p><p>Text</p></article>", "article", without=".ad"))
print(migrate.from_selector_map_code({"title": "h1::text", "tags": ["li::text"]}).splitlines()[-3].strip())
```

```text
# Title

Text
'title': T.css('h1').text().strip(),
```

## Бенчмарки

Автор запускает Criterion на Windows на сохранённых HTML-страницах и синтетических каталогах. В отчёте приводятся 95% доверительные интервалы, а ранний выход (early exit) выделен в отдельную нагрузку. GitHub Actions независимо измеряет Linux и macOS и прикладывает данные для отслеживания регрессий. [Методика бенчмарков и команды](docs/ru/architecture/benchmarks.md)

## Документация

| Раздел | Ссылки |
|---|---|
| Сайт документации | [m-16gt.github.io/oxide_parse/ru/](https://m-16gt.github.io/oxide_parse/ru/) · [docs/ru/index.md](docs/ru/index.md) |
| Учебник и рецепты | [Учебник Books to Scrape](docs/ru/tutorial/index.md) · [20 практических рецептов](docs/ru/recipes/index.md) |
| Руководства | [Быстрый старт](docs/ru/guide/01_quickstart.md) · [Шпаргалка по DSL](docs/ru/guide/02_dsl_cheatsheet.md) · [Выбор движка](docs/ru/guide/03_choosing_engine.md) · [HTML + JSON](docs/ru/guide/04_hybrid_html_json.md) · [Адаптивность и ремонт](docs/ru/guide/05_adaptive_and_repair.md) · [Follow и пагинация](docs/ru/guide/06_follow_and_crawling.md) · [RAG и миграция](docs/ru/guide/07_llm_rag_markdown.md) |
| Промпты для ИИ | [Генерация схемы](docs/ru/ai/prompt_generate_schema.md) · [Миграция парсера](docs/ru/ai/prompt_migrate.md) · [Самовосстановление](docs/ru/ai/prompt_self_healing.md) |
| Справочник | [Python API](docs/ru/reference/python_api.md) · [Границы](docs/ru/reference/boundaries.md) · [Спецификация IR](docs/ru/reference/ir_spec.md) · [CSS и XPath](docs/ru/reference/selectors_and_xpath.md) · [CLI](docs/ru/reference/cli.md) |
| Ядро и тесты | [Архитектура](docs/ru/architecture/overview.md) · [Соответствие стандартам](docs/ru/architecture/conformance.md) · [Бенчмарки](docs/ru/architecture/benchmarks.md) · [Публикация](docs/ru/architecture/publishing.md) · [Стандарт коммитов](docs/ru/architecture/commit_standard.md) · [Участие в разработке](CONTRIBUTING.ru.md) · [История изменений](CHANGELOG.ru.md) |
| Индексы для LLM | [llms.txt](llms.txt) · [llms-full.txt](llms-full.txt) · [CLAUDE.ru.md](CLAUDE.ru.md) |

Сообщайте об ошибках в [GitHub Issues](https://github.com/M-16gt/oxide_parse/issues). Для конфиденциальных сообщений об уязвимостях используйте [политику безопасности](SECURITY.ru.md).
