# Рецепты 17–20: RAG Markdown, Adaptive, PDF и сбои обхода

## 17. Статья для RAG в Markdown

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет | **Транспорт:** Оффлайн / HTTP-клиент

Выбирает `<article>`, убирает рекламные и служебные блоки (`without=".ad"`) и преобразует заголовки, ссылки, списки и таблицы в Markdown по стандарту [CommonMark](https://spec.commonmark.org/0.31.2/). Ссылка: [Crawl4AI Markdown generation](https://docs.crawl4ai.com/core/markdown-generation/).

```python
--8<-- "examples/recipes/r17_rag_markdown.py"
```

```text
--8<-- "examples/recipes/r17_rag_markdown.out"
```

## 18. Сайт поменял разметку (`adaptive`)

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет (LLM опционально через `repair`) | **Транспорт:** Оффлайн / HTTP-клиент

Обучает отпечатки структуры и значений на версии разметки v1, автоматически находит переименованные теги/классы на v2 (`threshold=0.35`) и формирует структурированный запрос ремонта при строгом пороге.

```python
--8<-- "examples/recipes/r18_adaptive_redesign.py"
```

```text
--8<-- "examples/recipes/r18_adaptive_redesign.out"
```

## 19. PDF с текстом и PDF-скан

- **Движок:** Python-хэлпер | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет (OCR-движок опционально в коллбэке) | **Транспорт:** Локально / OCR-коллбэк

Извлекает встроенный текст напрямую из несжатых и `FlateDecode` потоков PDF (поддерживается `ToUnicode` CMap), а при отсутствии текстового слоя автоматически вызывает ваш `ocr=`-коллбэк для скана.

```python
--8<-- "examples/recipes/r19_pdf_text_and_ocr.py"
```

```text
--8<-- "examples/recipes/r19_pdf_text_and_ocr.out"
```

## 20. Обход с частичными сбоями

- **Движок:** `lite` | **Мин. версия:** `oxide-parse >= 0.9.1.9` | **Внешние зависимости:** Нет (HTTP-клиент опционально) | **Транспорт:** Оффлайн / HTTP-клиент

Сочетает `crawl(..., on_error="collect")` (отсеивает циклы и сохраняет ошибки недоступных страниц без остановки обхода) и `follow(..., on_error="null")` для сохранения частично собранных данных. Таймауты и повторы настраиваются в вашем HTTP-клиенте (см. [Руководство по обходу](../guide/06_follow_and_crawling.md)).

```python
--8<-- "examples/recipes/r20_partial_failure_crawl.py"
```

```text
--8<-- "examples/recipes/r20_partial_failure_crawl.out"
```
