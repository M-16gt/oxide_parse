# Шаг 5: Готовый парсер Books to Scrape

Скачайте артефакты в одну папку (для `--offline` скачайте и 5 HTML-фикстур) или запустите скрипт прямо из корня репозитория:
- **Скрипт парсера:** [parser.py](../../examples/books_to_scrape/parser.py)
- **Экспортированная IR-схема:** [schema.json](../../examples/books_to_scrape/schema.json)
- **Ожидаемый JSON-результат:** [expected.json](../../examples/books_to_scrape/expected.json)
- **Оффлайн HTML-фикстуры** (положите рядом с `parser.py` для запуска `--offline`): [category_page1.html](../../examples/books_to_scrape/category_page1.html), [category_page2.html](../../examples/books_to_scrape/category_page2.html), [book_1000.html](../../examples/books_to_scrape/book_1000.html), [book_999.html](../../examples/books_to_scrape/book_999.html), [book_998.html](../../examples/books_to_scrape/book_998.html)

## Режимы запуска

Вы можете запустить парсер оффлайн на сохранённых HTML-снимках (`category_page1.html`, `category_page2.html`, `book_*.html`) или по сети с защитой `guard_fetch`:

```bash
# Оффлайн-запуск из отдельной папки со скачанными файлами
python parser.py --offline

# Оффлайн-запуск из корня репозитория
python docs/examples/books_to_scrape/parser.py --offline

# Живой запуск по HTTP (активны таймаут и защита от SSRF)
python parser.py --url https://books.toscrape.com/catalogue/category/books/mystery_3/index.html
```

## Полный скрипт

```python
--8<-- "examples/books_to_scrape/parser.py"
```

## Экспортированная IR-схема (`schema.json`)

```json
--8<-- "examples/books_to_scrape/schema.json"
```

## Ожидаемый вывод (`expected.json`)

```json
--8<-- "examples/books_to_scrape/expected.json"
```

Проверить валидность схемы в любой момент можно командой `oxide-parse validate docs/examples/books_to_scrape/schema.json --backend lite`.
