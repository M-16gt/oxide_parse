# Переход по ссылкам (`follow`), пагинация (`paginate`), `Session` и пакетная обработка

Ядро `oxide_parse` никогда не выполняет сетевой или дисковый ввод-вывод самостоятельно. Вместо этого подзапросы (`follow`, `paginate`) работают как детерминированный конечный автомат: движок выдаёт словари запросов, ваш собственный HTTP-клиент (`requests`, `httpx`, `aiohttp`, Playwright) загружает страницы, а вы передаёте ответы HTML/JSON обратно.

## `follow` (синхронный)

```python
from pprint import pprint
from oxide_parse import T, compile, follow

html = """
<div class="book"><h2>Dune</h2><a href="/b/1">Details</a></div>
<div class="book"><h2>Solaris</h2><a href="/b/2">Details</a></div>
"""
pages = {
    "https://books.example/b/1": '<span class="pages">412 pp</span>',
    "https://books.example/b/2": '<span class="pages">256 pp</span>',
}

schema = {
    "books": T.css(".book").map(follow(
        request={"url": T.css("a").attr("href").url()},
        meta={"title": T.css("h2").text()},
        schema={
            "title": T.meta("title"),
            "pages": T.css(".pages").text().int(),
        },
    )),
}

plan = compile(schema)

def my_fetch(url, **rest):
    return pages[url]

data = plan.extract(html, meta={"base_url": "https://books.example/"}, fetch=my_fetch)
pprint(data, sort_dicts=False)
```

```text
{'books': [{'title': 'Dune', 'pages': 412}, {'title': 'Solaris', 'pages': 256}]}
```

Ключевые детали контракта `follow`:

- Именованного аргумента `url=` нет — передавайте `request=`. Значениями внутри `request` могут быть любые выражения `T`, литералы или вложенные словари (`headers`, `method`, `params`). Всё вычисляется и пробрасывается в `fetch(**request)`.
- Передача простого выражения или строки (`follow(T.css("a").attr("href").url(), schema)`) — это сокращённая запись для `request={"url": ...}`.
- Если `request` или его `"url"` вычисляется в `None`, запрос не формируется, а поле принимает значение `None`.
- Загруженный документ автоматически наследует `meta["base_url"] = params["url"]`, если только это не переопределено в `follow(..., meta=...)`, поэтому относительные URL на подстраницах разрешаются относительно URL самой подстраницы.
- Глубина вложенности может быть произвольной (`follow` внутри `follow` или `paginate` внутри `follow`).
- Шаги конвейера, прицепленные после `follow(...)` (например, `.default(...)` или `["price"]`), применяются к результату загруженной подстраницы. Цепочка `follow(A).follow(B)` вычисляет `B` на документе, загруженном через `A` (отбрасывая результат подсхемы `A`).

## Пагинация (`paginate`)

Когда результаты разбиты по ссылкам `next` или курсорным токенам (например, друзья пользователя, комментарии, страницы поиска), описывайте пагинацию прямо в схеме с помощью `paginate(items, next, ...)` вместо написания ручных циклов `Session`:

```python
from pprint import pprint
from oxide_parse import T, compile, follow, paginate

social_pages = {
    "https://social.example/u/42": '<a class="friends" href="/u/42/friends">Friends</a>',
    "https://social.example/u/42/friends": (
        '<div class="friend">Ann</div><div class="friend">Bob</div>'
        '<a class="next" href="?page=2">Next</a>'
    ),
    "https://social.example/u/42/friends?page=2": (
        '<div class="friend">Vera</div><div class="friend">Dan</div>'
        '<a class="next" href="?page=3">Next</a>'
    ),
    "https://social.example/u/42/friends?page=3": '<div class="friend">Eve</div>',
}

friends_schema = {
    "friends": follow(
        T.css("a.friends").attr("href").url(),
        paginate(
            items=T.css(".friend").map(T.text()),
            next=T.css("a.next").attr("href").url(),
            max_items=3,
        ),
    )
}

def fetch_site(url, **rest):
    return social_pages[url]

out = compile(friends_schema).extract(
    social_pages["https://social.example/u/42"],
    meta={"base_url": "https://social.example/u/42"},
    fetch=fetch_site,
)
pprint(out, sort_dicts=False)
```

```text
{'friends': ['Ann', 'Bob', 'Vera']}
```

`paginate` использует тот же цикл `fetch` / `aextract` / `Session` и останавливается *до* отправки следующего запроса, как только срабатывает любое правило остановки:

- `max_items`: целевое число элементов; при достижении список усекается, и следующие страницы не запрашиваются.
- `max_pages`: максимум страниц, включая начальную (`max_pages=1` возвращает только текущую страницу). Если `max_pages` не задан, действует защитный предел в 10 000 страниц.
- `next` возвращает `None`, пустую/пробельную строку, `"#"`, `javascript:...` либо словарь, у которого `"url"` равен `None` или пуст.
- Обнаружение циклов: канонизированный запрос (`url` без `#fragment`, либо полный `params`, если есть дополнительные ключи вроде курсора или тела запроса) уже встречался в этой цепочке пагинации.
- Ключи родительского `meta` передаются между страницами, а `meta["base_url"]` автоматически обновляется из `"url"` каждой страницы.

## Асинхронный краулинг (`aextract`)

Используйте `await plan.aextract(...)`, чтобы загружать один уровень запросов конкурентно. Ваша функция `fetch` может быть как синхронной, так и `async`:

```python
# skip-doctest
import aiohttp

async def afetch(url, headers=None, **rest):
    async with http_session.get(url, headers=headers) as resp:
        return await resp.text()

data = await plan.aextract(html, meta={"base_url": "https://books.example/"}, fetch=afetch)
```

Все ожидающие запросы одного раунда выполняются конкурентно через `asyncio.gather`. Документы размером от 64 KiB разбираются в `asyncio.to_thread` с отпусканием GIL в Rust, чтобы цикл событий оставался отзывчивым.

## Ручной цикл краулера с `Session`

Когда ваш краулер управляет собственными приоритетными очередями, повторами, лимитами частоты, прокси или совмещает сетевые загрузки с LLM-восстановлением в одном планировщике, управляйте `plan.start()` напрямую:

```python
sess = plan.start(html, meta={"base_url": "https://books.example/"})
while not sess.done:
    answers = []
    for r in sess.requests():
        if r["kind"] == "fetch":
            answers.append((r["id"], my_fetch(**r["params"])))
        else:  # kind == "repair" для сломанных адаптивных селекторов
            answers.append((r["id"], None))
    sess.resume(answers)

print(sess.result())
```

```text
{'books': [{'title': 'Dune', 'pages': 412}, {'title': 'Solaris', 'pages': 256}]}
```

Заметки по `Session`:
- `sess.pending()` фильтрует `sess.requests()` по `kind == "fetch"`; `sess.repairs()` фильтрует по `kind == "repair"`; `sess.repair_batches()` группирует сломанные селекторы по скелету контейнера.
- `sess.done` становится `True`, как только не остаётся ни одного fetch-запроса (восстановления необязательны; отклонённые восстановления остаются `None`).
- Вызовите `sess.detailed()` вместо `sess.result()`, чтобы получить карантинные `errors`, неразрешённые `misses` и применённые `repairs`.
- Асинхронные аналоги: `await plan.astart(...)` и `await sess.aresume(answers)`.

## Параллельное пакетное извлечение (`extract_batch`)

Когда документы уже находятся в памяти (архив, пакет Kafka, кэш ответов), извлекайте данные параллельно на пуле потоков Rayon с отпущенным GIL:

```python
docs = ["<h1>10</h1>", "<h1>error</h1>", "<h1>30</h1>"]
batch_plan = compile({"count": T.css("h1").text().int()}, backend="auto")

results, failures = batch_plan.extract_batch(docs, threads=4, errors="collect")
print("results:", results)
print("failures:", failures)
```

```text
results: [{'count': 10}, None, {'count': 30}]
failures: [{'index': 1, 'message': 'extraction error at `$.count`: int: no number in "error"'}]
```

При `errors="raise"` (по умолчанию) первый сбойный документ выбрасывает исключение, а `extract_batch` возвращает список результатов напрямую. При `errors="collect"` возвращается пара `(results, failures)` со значениями `None` на сбойных индексах. `plan.extract_many(docs)` — удобное сокращение, когда нужен только режим `errors="raise"`. Оба метода принимают любой `Iterable` (для `list`/`tuple` используется путь без копирования; генераторы потребляются за один проход).

## Безопасность: SSRF и недоверенные URL

Операции `follow` и `paginate` передают извлечённые URL вашему обработчику `fetch`. Чтобы ограничить недоверенные ссылки, оберните обработчик в `guard_fetch`, отфильтруйте схемы через `T.url(schemes=("http", "https"))` и оставьте `allow_private=False` в `crawl()` и `acrawl()`.

Обёртка проверяет URL, переданный обработчику, предварительно выполняя NFKC/IDNA-нормализацию имени хоста (включая Unicode-точки и полноширинные цифры) перед проверками `allowed_hosts` и приватных сетей (`canonicalize_url` нормализует хосты так же). Проверка DNS включается явно через `resolve_dns=True`. Для недоверенных страниц также задайте ограничения адресов назначения на уровне HTTP-транспорта и отключите автоматические перенаправления либо проверяйте адрес каждого перенаправления.

```python
from oxide_parse import OxideParseError, T, compile, follow, guard_fetch

safe_fetch = guard_fetch(my_fetch, allowed_schemes=("http", "https"), allow_private=False)
safe_schema = follow(T.css("a").attr("href").url(schemes=("http", "https")), T.css("h1").text())

# Ссылки с не-HTTP схемами в T.url(schemes=...) превращаются в None и не вызывают fetch
print(compile(safe_schema).extract('<a href="javascript:alert(1)">x</a>', fetch=safe_fetch))

try:
    safe_fetch(url="http://169.254.169.254/latest/meta-data/")
except OxideParseError:
    print("blocked private/metadata URL")
```

```text
None
blocked private/metadata URL
```
