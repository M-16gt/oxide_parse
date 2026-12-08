# Границы ответственности: извлечение, HTTP и браузер

`oxide_parse` разделяет чистое CPU-извлечение данных, сетевой ввод-вывод и автоматизацию браузерного JavaScript-окружения. Чёткое разделение слоёв сохраняет детерминизм парсинга, работу без GIL в Rust и тестируемость без сети.

## Матрица ответственности

| Задача | Ответственный слой | Примечания |
|---|---|---|
| Парсинг HTML/XML/JSON, CSS и XPath | `oxide_parse` | Нативные движки на Rust (`stream`, `lite`, `scraper`, `xml`, `json`) |
| IR схемы, валидация и генерация кода | `oxide_parse` | `to_ir`, `validate_ir`, `decompile`, `ir.schema.json` |
| Конечный автомат (`follow`, `paginate`, `repair`) | `oxide_parse` | `Session` без I/O передаёт URL и ремонты драйверу |
| Канонизация URL и защита от SSRF | `oxide_parse` | `canonicalize_url`, `validate_fetch_url`, `guard_fetch` |
| HTTP-запросы, cookies, TLS, таймауты, повторы | Ваш HTTP-клиент (`urllib`, `httpx`, `aiohttp`) | Передаётся через коллбэк `extract(..., fetch=...)` или `crawl(..., fetch=...)` |
| Выполнение JS, клики, скролл, `:hover`/`:focus`, съём Shadow DOM и `iframe` | Браузерный драйвер (`playwright`, `crawlee`, CDP) | Получает итоговый HTML или фрагмент и передаёт его в `oxide_parse` |

## Минимальный пример разделения слоёв

HTTP-функция управляет заголовками, таймаутами и повторными попытками, а `oxide_parse` выполняет разрешение относительных URL, выполнение схемы и поиск по подписям в таблицах:

```python
--8<-- "examples/home/boundaries_demo.py"
```

```text
--8<-- "examples/home/boundaries_demo.out"
```

## Когда браузер не нужен

- Статические карточки каталога, таблицы, JSON-LD, Microdata, OpenGraph, `__NEXT_DATA__`, Next.js Flight (`self.__next_f`).
- Многостраничные HTML-каталоги, XML Sitemap, ленты RSS/Atom и JSON/REST/GraphQL API.
- Гибридные SPA-сайты, где браузер вызывает доступный по HTTP XHR/fetch-запрос с JSON или HTML-фрагментами (`parse_html`).

## Когда браузер необходим

- Сайты, требующие выполнения клиентского JS или живых состояний интерфейса (`:hover`, `:focus`, вычисляемая видимость).
- Бесконечные ленты и кнопки «Показать ещё», для которых нет воспроизводимого API с курсором или смещением.
- Открытые компоненты Shadow DOM (`element.shadowRoot.innerHTML`) или сторонние `<iframe>` (`closed` shadow roots недоступны из стандартных DOM-скриптов).
