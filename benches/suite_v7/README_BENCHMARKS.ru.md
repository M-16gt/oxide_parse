# Расширенный набор бенчмарков `oxide_parse` (v7.2+)

Этот набор преследует две цели:
1. **Сравнение с конкурентами**: `frostwork`, `selectolax` (lexbor), `lxml`, `parsel`, `scrapling` (обычный + адаптивный), `beautifulsoup4`, `crawl4ai`, `markdownify` и `html2text`.
2. **Внутреннее профилирование узких мест** на специализированных нагрузках: Early Exit, глубокие CSS-комбинаторы, XPath 1.0, гибридный HTML+JSON (`__NEXT_DATA__`), «грязный» HTML с текстом/сущностями, адаптивная релокация селекторов, пакетное извлечение на Rayon, преобразование HTML в Markdown и накладные расходы на создание объектов Python.

---

## Быстрый старт

### 1. Файлы (`benches/suite_v7/`)
- `README_BENCHMARKS.md`
- `competitors.py`
- `generators.py`
- `suite_scenarios.py`
- `run_all_benchmarks.py`

### 2. Установка конкурентов
Библиотеки-конкуренты находятся в опциональной группе `bench` (Scrapling и Frostwork требуют Python 3.10+). Прогонщик автоматически определяет установленные пакеты и отмечает отсутствующие в отчёте.

```bash
uv sync --extra bench
```

### 3. Запуск бенчмарков

```bash
# Стандартный прогон
uv run --extra bench python -u benches/suite_v7/run_all_benchmarks.py --output benchmarks/v7_run

# Быстрый дымовой прогон (размеры каталога 100 / 1000, repeat=3)
uv run --extra bench python -u benches/suite_v7/run_all_benchmarks.py --quick --output benchmarks/v7_quick

# Полный прогон с паузами охлаждения CPU
uv run --extra bench python -u benches/suite_v7/run_all_benchmarks.py --full --cooldown 2.0 --output benchmarks/v7_full

# Запуск выбранных сценариев по подстроке
uv run --extra bench python -u benches/suite_v7/run_all_benchmarks.py --filter adaptive,xpath,bottleneck
```

В выходной каталог записываются три файла:
- `results.json` — сырые замеры времени, версии пакетов, метаданные машины и расширения, пропуски и ошибки.
- `BENCHMARK_REPORT.md` — отформатированная сводка в Markdown на английском со сравнительными таблицами.
- `BENCHMARK_REPORT.ru.md` — отформатированная сводка в Markdown на русском с идентичными таблицами и метриками.

---

## Сценарии

| # | Сценарий | Что тестируется | Конкуренты |
|---|---|---|---|
| **01** | `catalog_scaling` | Масштабирование каталога (100 / 1 000 / 10 000 карточек) с `noise=True` и `False`, а также `extract()` против `run_native()`. | `lite`, `stream`, `scraper`, `frostwork`, `selectolax`, `lxml`, `parsel`, `scrapling`, `bs4` |
| **02** | `early_exit_head` | Извлечение `<title>`, мета-тегов OpenGraph и первого элемента в начале страницы размером ~2.5 МиБ. | Все HTML-движки |
| **03** | `deep_css_combinators` | Глубокая вложенность (25 уровней) + сложные селекторы (`> + :not() :nth-child() [attr^=]`). | `lite`, `stream`, `scraper`, `selectolax`, `parsel` |
| **04** | `xpath_torture` | Запросы XPath 1.0: предикаты, `contains()`, `following-sibling::`, `parent::`, `count()`. | `lite`, `scraper`, `lxml`, `parsel` |
| **05** | `hybrid_html_json` | SSR-страница Next.js: HTML + JSON внутри `<script id="__NEXT_DATA__">` (`.parse_json()` против парсера + `json.loads()`). | `lite`, `stream`, `scraper`, `selectolax + json`, `lxml + json` |
| **06** | `text_and_entities` | Зашумлённая разметка статьи: удаление рекламы/скриптов (`without=".ad"`) + декодирование сущностей. | `lite`, `scraper`, `selectolax`, `bs4 + lxml` |
| **07** | `adaptive_redesign` | Против `scrapling(adaptive=True)`: горячий путь (совпадение) и холодный путь релокации (перевёрстанный DOM на 400 и 1 600 узлов). | `oxide_parse [lite]`, `oxide_parse [scraper]`, `scrapling` |
| **08** | `batch_parallel` | 32 документа параллельно (`plan.extract_many(docs)`, Rayon, GIL освобождается) против однопоточных циклов. | `lite`, `stream`, `scraper`, `selectolax` |
| **09** | `internal_bottlenecks` | Внутренний профилировщик: быстрая цена US против локализованной цены, 2 селектора против 11 селекторов (включая промахи). | `lite`, `stream`, `scraper` |
| **10** | `markdown_rag` | HTML -> Markdown для RAG (`T.css("body").markdown()` против `markdownify` и `html2text`, 300 блоков). | `lite`, `scraper` |
| **11** | `scrapling_bench` | Нагрузки из бенчмарка Scrapling: 5 000 вложенных элементов и `find_similar()` против списка `adaptive` на 500 карточках. | `lite`, `stream`, `scraper`, `scrapling`, `frostwork`, `selectolax`, `parsel`, `lxml`, `bs4` |
| **12** | `selectolax_bench` | Нагрузка из `examples/benchmark.py` библиотеки Selectolax: удаление `script`/`style`, весь текст `body` + `title` + 800 ссылок. | `lite`, `stream`, `scraper`, `selectolax`, `lxml`, `parsel`, `bs4` |
| **13** | `frostwork_bench` | Нагрузки `frostwork.Page`: сгруппированные предложения (~2 000 элементов) и `first_only` Early Exit на ~1.6 МиБ HTML. | `lite`, `stream`, `scraper`, `frostwork`, `selectolax`, `parsel`, `scrapling` |
| **14** | `parsel_quotes_bench` | Шаблон каталога цитат Scrapy/Parsel (500 карточек цитат со вложенными тегами). | `lite`, `scraper`, `frostwork`, `selectolax`, `lxml`, `parsel`, `scrapling`, `bs4` |
| **15** | `crawl4ai_nested_bench` | Вложенный e-commerce каталог Crawl4AI (30 категорий x 4 товара со вложенными деталями/характеристиками/отзывами/похожими товарами). | `lite`, `scraper`, `crawl4ai`, `selectolax`, `parsel` |

## Правила корректности и замеров

- Каждый извлечённый результат проверяется за пределами замеряемого участка.
- Перед каждым прогоном релокации `adaptive` свежий план обучается на эталонной странице вне таймера; таймер охватывает разбор перевёрстанного HTML и релокацию элементов.
- `Modest` больше не доступен в `selectolax 1.x`; отсутствующие опциональные пакеты корректно фиксируются в отчёте.
- `--repeat` задаёт число прогонов на случай, `--cooldown` задаёт длительность паузы в секундах между группами сценариев, а `--quick` ограничивает масштабирование каталога 1 000 элементами, при этом все специализированные нагрузки выполняются в полном объёме.
