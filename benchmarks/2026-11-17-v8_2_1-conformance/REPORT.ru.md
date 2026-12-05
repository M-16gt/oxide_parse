# Отчёт о соответствии стандартам

Сгенерирован (UTC): 2026-11-17T13:15:30.192176+00:00.

Строгие проверки сохраняют эталонные ожидания upstream. Расхождения и проверенные архитектурные различия зафиксированы ниже.

Проценты PASS ниже учитывают только выполненные строгие сравнения. Неподдерживаемые случаи и известные архитектурные различия учтены отдельно.

| Группа | PASS | FAIL | ERROR | UNSUPPORTED | KNOWN_DIFFERENCE | Доля PASS |
|---|---:|---:|---:|---:|---:|---:|
| embedded_invariant | 10 | 0 | 0 | 0 | 0 | 100.0 |
| html5lib_invariant | 295 | 0 | 0 | 0 | 0 | 100.0 |
| html5lib_tree_oracle | 288 | 0 | 0 | 0 | 7 | 100.0 |
| css_upstream | 87 | 0 | 0 | 41 | 1 | 100.0 |
| css_stream_invariant | 76 | 0 | 0 | 53 | 0 | 100.0 |
| css_scraper_oracle | 82 | 0 | 0 | 42 | 5 | 100.0 |
| xpath_lxml | 318 | 0 | 0 | 60 | 0 | 100.0 |
| native_embedded_css | 74 | 0 | 0 | 0 | 0 | 100.0 |
| native_embedded_tree | 4 | 0 | 0 | 0 | 0 | 100.0 |
| native_embedded_xpath | 36 | 0 | 0 | 0 | 0 | 100.0 |
| native_external_tokenizer | 472 | 0 | 0 | 13 | 0 | 100.0 |
| native_external_tree | 256 | 0 | 0 | 0 | 39 | 100.0 |
| native_selector_capabilities | 0 | 0 | 0 | 0 | 0 | n/a |

## Область покрытия и ограничения

- Проверки HTML-дерева проецируют контейнеры html/head/body, комментарии и doctype. Сравнивается остальная структура; это не полная сертификация HTML5.
- Фикстуры fragment-context и scripting-flag помечены отдельно. Инварианты lite/stream по-прежнему запускают вход как отдельные документы.
- Проверки токенизатора проецируют токены Comment/DOCTYPE и объединяют смежные токены Character. Позиции ошибок парсинга библиотекой не раскрываются.
- CSS использует всю таблицу cascadia selectorTests и 15 начальных неизменяемых проверок Sizzle. Динамические JS-тесты, NWMatcher/Qwery и WPT domxpath не импортировались.
- XPath использует зафиксированные файлы выражений libxml2 и явные тесты общих HTML-путей против lxml. Тесты контекста XML-документов сохранены только как исходные данные.
- Отсутствующие возможности upstream явно помечаются как UNSUPPORTED. Неожиданные ошибки компиляции или извлечения помечаются как ERROR и проваливают pytest.
- Скалярные числа XPath допускают относительную погрешность 1e-14 (кроме знака нуля); сравнения lite/stream используют каноническое побайтовое равенство JSON.
- Происхождение данных и индекс файлов результатов см. в python_results.json. Файлы python_<group>.json и native_*.json содержат каждый вход, селектор/выражение, ожидаемое и фактическое значения и ошибку.

## Воспроизведение

```powershell
$env:CONFORMANCE_REPORT_DIR = './benchmarks/2026-11-17-v8_2_1-conformance'
cargo test -p oxide_parse-core --features full --test conformance -- --nocapture
uv run --extra bench pytest tests/test_conformance.py -q --tb=short
```

## Стресс-тест на реальном документе

Источник https://html.spec.whatwg.org/, 15,980,221 байт. Тот же кэшированный реальный вход; запуск процесса и компиляция исключены; один прогрев; порядок движков задан seed; терморежим и нагрузка не изолированы. Расхождение результатов делает сравнение скорости недействительным.

| Движок | Медиана (мс) | Статус |
|---|---:|---|
| selectolax | 408.6640999885276 | PASS |
| stream | 131.9146000314504 | PASS |
| lite | 212.74250000715256 | PASS |
| scraper | 749.9413000186905 | PASS |

```json
[
  {
    "engines": [
      "lite",
      "stream"
    ],
    "status": "PASS",
    "differences": {}
  },
  {
    "engines": [
      "lite",
      "scraper"
    ],
    "status": "PASS",
    "differences": {}
  },
  {
    "engines": [
      "scraper",
      "selectolax"
    ],
    "status": "PASS",
    "differences": {}
  }
]
```
