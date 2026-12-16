# Рецепты 14–16: JavaScript и браузер

Эти сценарии либо обращаются напрямую к JSON API бэкенда, либо комбинируют `oxide_parse` с браузерной автоматизацией (`playwright` или `crawlee`). См. [Границы: извлечение, HTTP и браузер](../reference/boundaries.md).

## 14. Данные появляются после JavaScript

- **Движок:** `json` (путь A) / `auto` (путь B) | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** API: Нет · Браузер: `playwright` | **Транспорт:** HTTP или браузер

Сначала проверьте вкладку Network: сайты вроде [Quotes to Scrape JS](https://quotes.toscrape.com/js/) часто отдают данные через JSON API без запуска браузера ([Scrapy — dynamic content](https://docs.scrapy.org/en/latest/topics/dynamic-content.html)). Если же рендеринг обязателен, получите `page.content()` через Playwright и передайте HTML в `oxide_parse`:

```python
# skip-doctest: фрагмент браузерного драйвера (требуется `pip install playwright`)
from playwright.sync_api import sync_playwright
from oxide_parse import T, compile

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page()
    page.goto("https://quotes.toscrape.com/js/", wait_until="networkidle")
    rendered_html = page.content()
    browser.close()
```

Оффлайн-сравнение извлечения (ответ API JSON против отрендеренного DOM):

```python
--8<-- "examples/recipes/r14_after_javascript.py"
```

```text
--8<-- "examples/recipes/r14_after_javascript.out"
```

## 15. Кнопка «Показать ещё» и бесконечная лента

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** `playwright` или `crawlee` | **Транспорт:** Требуется браузер

Используйте Playwright, [Crawlee Python](https://crawlee.dev/python/docs/quick-start) или [Crawl4AI page interaction](https://docs.crawl4ai.com/core/page-interaction/) для нажатия кнопки «Показать ещё» или прокрутки на [ToScrape Sandbox](https://sites.toscrape.com/), а затем передайте итоговый HTML в `oxide_parse` и удалите повторы через `.unique(by=T["id"])`:

```python
# skip-doctest: фрагмент кликов/скролла в браузере
for _ in range(3):
    page.get_by_role("button", name="Show more").click()
    page.wait_for_load_state("networkidle")
feed_html = page.locator("#feed").inner_html()
```

Оффлайн-извлечение и дедупликация:

```python
--8<-- "examples/recipes/r15_load_more_infinite_scroll.py"
```

```text
--8<-- "examples/recipes/r15_load_more_infinite_scroll.out"
```

## 16. `iframe` и открытый Shadow DOM

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** `playwright` для живых фреймов/shadow roots | **Транспорт:** Браузер для внешних фреймов и shadow roots (`srcdoc` работает оффлайн)

Браузерный драйвер сериализует открытые Shadow DOM (`el.shadowRoot.innerHTML`) и содержимое `<iframe>` (`contentDocument`); закрытые (`closed`) shadow roots недоступны из обычных DOM-скриптов. Встроенный `<iframe srcdoc="...">` разбирается полностью оффлайн через `.parse_html()`. Ссылки: [Playwright locators (Shadow DOM)](https://playwright.dev/docs/locators#locate-in-shadow-dom) · [Playwright frames](https://playwright.dev/docs/frames).

```python
--8<-- "examples/recipes/r16_iframe_and_shadow_dom.py"
```

```text
--8<-- "examples/recipes/r16_iframe_and_shadow_dom.out"
```
