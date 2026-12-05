# Дистилляция страниц, Markdown для RAG и миграция схем

`oxide_parse` включает утилиты для подготовки HTML к подаче в языковые модели и конвертации существующих описаний скраперов.

## Скелет HTML для промптов LLM (`distill`)

Исходные страницы нередко занимают сотни килобайт из-за `<script>`, `<style>`, `<svg>`, трекинговых атрибутов и длинных списков почти одинаковых карточек. `distill()` сжимает HTML до компактного структурного скелета: удаляет скрипты, стили, SVG и шумные атрибуты, обрезает длинный текст и сворачивает последовательности однотипных соседних элементов:

```python
from oxide_parse import T, compile, distill

cards = "".join(f'<li class="item" data-track="{i}"><a href="/i/{i}">Item {i}</a></li>' for i in range(10))
html = f"""
<html><head><style>.x{{}}</style></head>
<body>
  <nav>Menu</nav>
  <main class="content">
    <h1>Overview</h1>
    <p>First <b>paragraph</b> of text.</p>
    <ul class="list">{cards}</ul>
  </main>
  <script>var x = 1;</script>
</body></html>
"""

print(distill(html, max_chars=2000))
```

```text

<html>
  <head></head>
  <body>
    <nav>Menu</nav>
    <main class="content">
      <h1>Overview</h1>
      <p>First
        <b>paragraph</b>of text.</p>
      <ul class="list">
        <li class="item">
          <a href="/i/0">Item 0</a></li>
        <li class="item">
          <a href="/i/1">Item 1</a></li>
        <!-- +8 similar <li class="item"> --></ul></main></body></html>
```

`.distill(...)` можно вызывать и внутри схемы, чтобы сжать отдельный раздел страницы наряду со структурированными полями:

```python
schema = {
    "title": T.css("h1").text(),
    "main_skeleton": T.css("main").distill(keep=2, max_text=80, max_chars=4000),
}
data = compile(schema, backend="auto").extract(html)
print(data["title"])
print("<!-- +8 similar" in data["main_skeleton"])
```

```text
Overview
True
```

И `distill()`, и `.distill()` требуют движок `lite` (включён в стандартные wheel-пакеты на PyPI).

## HTML в Markdown (`markdown`)

Для загрузки данных в RAG-пайплайны в `oxide_parse` встроен Rust-конвертер HTML в Markdown (`oxide_parse.markdown()` и `T.markdown()`). Он форматирует заголовки, абзацы, списки, ссылки, изображения, выделение, блоки кода, цитаты и таблицы, пропуская `<script>`, `<style>`, `<svg>` и любые элементы, подходящие под `without=`:

```python
from oxide_parse import markdown

article = """
<article>
  <h1>Overview</h1>
  <p>First <b>paragraph</b> of text.</p>
  <div class="ad">Advertisement</div>
  <ul><li>Item A</li><li>Item B</li></ul>
</article>
"""

md = markdown(article, selector="article", without=".ad")
print(md)
```

```text
# Overview

First **paragraph** of text.

- Item A
- Item B
```

Внутри схемы пишите `T.css("article").markdown(without=".ad")`. Требует DOM-движок (`lite` или `scraper`); в бенчмарках v8.5 на статье из 300 блоков `lite` отработал за 1,5 мс, а `scraper` за 7,3 мс против 140 мс у `html2text` и 197 мс у `markdownify`.

## Детерминированная миграция без LLM

Существующие декларативные JSON-схемы Crawl4AI и плоские карты селекторов Scrapy/Parsel детерминированно конвертируются за миллисекунды через `oxide_parse.migrate` и могут быть сразу декомпилированы обратно в код Python:

```python
from oxide_parse import Plan, migrate

crawl4ai_strategy = {
    "name": "Catalog",
    "baseSelector": ".card",
    "fields": [
        {"name": "title", "selector": "h2", "type": "text"},
        {"name": "price", "selector": ".price", "type": "regex", "pattern": r"(\d+)", "default": "0"},
        {"name": "url", "selector": "a", "type": "attribute", "attribute": "href"},
    ],
}

ir = migrate.from_crawl4ai(crawl4ai_strategy)
print(migrate.from_crawl4ai_code(crawl4ai_strategy), end="")
```

```text
from oxide_parse import T

schema = T.css('.card').map({
    'title': T.css('h2').text(strip=True),
    'price': T.css('.price').text(strip=True).regex('(\\d+)', 1).default('0'),
    'url': T.css('a').attr('href'),
})
```

Конвертер поддерживает `JsonCssExtractionStrategy`, `JsonXPathExtractionStrategy` (включая обёртки `CrawlerRunConfig.dump()`), `list` / `nested_list` / `nested`, `baseFields`, `transform` и `default`. Неподдерживаемые конструкции (`computed`, `source`) выбрасывают `MigrationError` с точным путём к полю.

Для плоских карт селекторов в стиле Scrapy / Parsel (`::text`, `::attr(href)`, `["li::text"]`, `"_base": ".card"`) используйте `from_selector_map` и `from_selector_map_code`:

```python
print(migrate.from_selector_map_code({
    "title": "h1::text",
    "tags": ["li.tag::text"],
    "next": "a.next::attr(href)",
}), end="")
```

```text
from oxide_parse import T

schema = {
    'title': T.css('h1').text().strip(),
    'tags': T.css('li.tag').map(T.text().strip()),
    'next': T.css('a.next').attr('href'),
}
```

Оба конвертера доступны также через CLI (`oxide-parse migrate --from crawl4ai strategy.json --format python`). Для перевода императивного кода BeautifulSoup, Scrapy или selectolax с помощью LLM см. [docs/ai/prompt_migrate.md](../ai/prompt_migrate.md).
