# Промпт: миграция парсеров на `oxide_parse`

## Когда LLM не нужна

Декларативные JSON-стратегии Crawl4AI (`JsonCssExtractionStrategy`, `JsonXPathExtractionStrategy`, дампы `CrawlerRunConfig`) и плоские карты селекторов Scrapy/Parsel (`{"title": "h1::text", "tags": ["li::text"]}`) конвертируются детерминированно за миллисекунды:

```bash
oxide-parse migrate --from crawl4ai strategy.json --format python -o schema.py
oxide-parse migrate --from selector-map selectors.json --format python -o schema.py
```

Или из Python: `oxide_parse.migrate.from_crawl4ai_code(strategy)` и `from_selector_map_code(mapping)`.

Для императивного кода на BeautifulSoup, Scrapy, lxml, Selectolax или Scrapling используйте таблицу соответствий и промпт ниже (либо выведите промпт под конкретный источник из CLI через `oxide-parse prompt migrate --from bs4`).

```bash
oxide-parse prompt migrate --from bs4   # варианты: bs4, scrapy, selectolax, lxml, crawl4ai
```

## Таблица соответствий примитивов

| Источник | Старый код | Эквивалент в `oxide_parse` |
|---|---|---|
| **Crawl4AI** | `JsonCssExtractionStrategy({"baseSelector": ".card", "fields": [...]})` | `T.css(".card").map({...})` |
| **Crawl4AI** | `{"name": "p", "selector": ".price", "type": "text"}` | `"p": T.css(".price").text(strip=True)` |
| **Crawl4AI** | `{"name": "u", "selector": "a", "type": "attribute", "attribute": "href"}` | `"u": T.css("a").attr("href")` |
| **Crawl4AI** | `result.markdown` | `T.css("article").markdown()` / `oxide_parse.markdown(html)` |
| **Scrapy / Parsel** | `sel.css("h1::text").get(default="")` | `T.css("h1").text().default("")` |
| **Scrapy / Parsel** | `sel.css("a::attr(href)").getall()` | `T.css("a").map(T.attr("href"))` |
| **Scrapy / Parsel** | `sel.css(".p::text").re_first(r"(\d+)")` | `T.css(".p").text().regex(r"(\d+)", 1)` |
| **Scrapy / Parsel** | `response.urljoin(href)` | `T.attr("href").url()` (+ `meta={"base_url": url}`) |
| **Scrapy / Parsel** | `response.follow(href, callback=self.parse_item, cb_kwargs=...)` | `follow(request=T.attr("href").url(), schema=..., meta=...)` |
| **Цикл по страницам** | `while next_url: ... next_url = sel.css("a.next::attr(href)").get()` | `paginate(items=..., next=T.css("a.next").attr("href").url())` |
| **BeautifulSoup** | `soup.select_one("h1").get_text(" ", strip=True)` | `T.css("h1").text(" ", strip=True)` |
| **BeautifulSoup** | `for x in el.select(".ad"): x.decompose(); el.get_text()` | `T.text(without=".ad")` |
| **BeautifulSoup** | `float(re.sub(r"[^\d.]", "", txt))` | `T.text().float()` |
| **Selectolax** | `tree.css_first(".name").text(strip=True)` | `T.css(".name").text().strip()` |
| **Selectolax** | `tree.strip_tags(["script", "style", ".ad"])` | `T.text(without=".ad")` (`script`/`style` уже исключаются) |
| **Scrapling** | `page.css(".price", adaptive=True).first.text` | `T.css(".price", adaptive="price").text()` |
| **Scrapling** | `page.css(".card", adaptive=True)` (список карточек) | `T.css(".card", adaptive="cards").map({...})` |
| **Next.js / Nuxt** | `json.loads(soup.select_one("#__NEXT_DATA__").text)["props"]...` | `T.css("script#__NEXT_DATA__").text().parse_json()["props"]...` |

## Системный промпт (для копирования)

```markdown
Вы мигрируете парсеры на `oxide_parse` (Python DSL + движок выполнения на Rust).
Преобразуйте предоставленный код извлечения данных или JSON-стратегию (Crawl4AI, Scrapy/Parsel, BeautifulSoup, lxml, Selectolax, Scrapling) в чистую декларативную схему `oxide_parse`.

## Правила миграции
1. Заменяйте императивные циклы `for item in ...` на `.map({...})`.
2. Убирайте шаблонный код `if el is not None else None` — каждая цепочка безопасна к `None` по умолчанию; используйте `.default(...)` для явных запасных значений.
3. Заменяйте ручную очистку цен (`re.sub`, `.replace("$", "").replace(",", "")`) на `.float()` или `.int()` (встроенная поддержка `"$1,299.50"`, `"19,99 €"`, `"12 990 ₽"`).
4. Заменяйте вызовы `decompose()` / `strip_tags()` на `T.text(sep=" ", strip=True, without="...")` (`<script>` и `<style>` пропускаются автоматически).
5. Преобразуйте встроенные вызовы `json.loads(...)` над тегами `<script>` в `.parse_json()[...]`, `.js_json("var_name")[...]` или `T.json_ld("Type")`.
6. Преобразуйте логику перехода по ссылкам (`requests.get`, `response.follow`) в Zero-IO `follow(request={"url": ...}, schema={...}, meta={...})`, а циклы постраничного обхода — в `paginate(items=..., next=...)`, приложив минимальный пример `plan.extract(html, fetch=...)`.
7. Преобразуйте обращения Scrapling с `adaptive=True` в `T.css(sel, adaptive="<field_key>")` и передайте `adaptive_store="store.json"` в `compile()`.
8. Псевдоэлементы Scrapy `::text` и `::attr(x)` являются невалидным CSS в `oxide_parse` — используйте вместо них методы конвейера `.text()` и `.attr("x")`. Учтите, что `::text` в Parsel возвращает текстовые узлы прямых потомков, тогда как `T.text()` возвращает текст всех потомков.
9. Когда внутри карточки нужны прямые дочерние элементы (CSS `> .title`), пишите `:scope > .title`.

## Результат
1. Полный готовый к запуску фрагмент кода `oxide_parse` (`schema = ...`, `plan = compile(schema, backend="auto")`).
2. **Примечания по миграции** (3–5 кратких пунктов: удалённый шаблонный код, выбранный движок, тонкие семантические отличия).
3. Код, не относящийся к извлечению (запись в БД, аутентификация, кастомное планирование сессий), оставляйте за пределами `schema`, вокруг `plan.extract()` / `plan.start()`.
```
