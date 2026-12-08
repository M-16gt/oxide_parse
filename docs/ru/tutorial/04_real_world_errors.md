# Шаг 4: Обработка ошибок в реальных данных

При реальном сборе данных встречаются битые поля в карточках (цена `"N/A"`) и временные сбои HTTP (`503 Service Unavailable`) на страницах деталей. Без явной политики обработки сбоев одна проблемная запись прервёт весь разбор.

На этом шаге используется повреждённый снимок (`category_corrupted.html`):
- Карточка 1 (`A Light in the Attic`) корректна, а её детальная страница доступна.
- Карточка 2 (`Broken Price Book`) содержит цену `"N/A"`. Политика `.map(..., on_error="skip")` отправляет эту запись в карантин и продолжает разбор карточки 3.
- Карточка 3 (`Unavailable Detail Book`) ведёт на отсутствующий `book_missing.html`, вызывая `RuntimeError("HTTP 503 ...")`. Параметр `follow(..., on_error="null")` сохраняет саму карточку (`details: None`), записывая путь и сообщение в `det.errors`.

## Схема и вывод (`backend="lite"`)

```python
--8<-- "examples/books_to_scrape/step4_errors.py"
```

```text
--8<-- "examples/books_to_scrape/step4_errors.out"
```

**Далее:** [Шаг 5 — Готовый парсер](05_complete_parser.md).
