# Промпт: самовосстановление сломанных селекторов (`repair` / `repair_batch`)

Когда селектор с флагом `adaptive` перестаёт находить элементы, а перепривязка по отпечатку элемента падает ниже `threshold`, `oxide_parse` отправляет запрос на восстановление в ваш колбэк — как правило, подключённый к LLM.

См. также [05_adaptive_and_repair.md](../guide/05_adaptive_and_repair.md).

## Входные данные (`repair_batch`)

`plan.extract(html, repair_batch=ask_llm)` и `plan.extract_or_repair(html, repair_batch=ask_llm)` группируют все поля, сломавшиеся внутри одного HTML-контейнера, в единый запрос:

- `doc`, `url`: идентификатор документа и URL (если есть);
- `scope`: `"container"` (сжатый прежний родительский контейнер) или `"page"` (вся сжатая страница, если контейнер не найден);
- `skeleton`: сжатый HTML-скелет этой области;
- `schema`: скомпилированное IR схемы;
- `fields`: список объектов `{id, key, css, fingerprint, previous_error?}`:
  - `fingerprint` хранит старые `tag`, `attrs`, `text`, `path`, `parent`, `prev`, `next`, `children` и до 3 ранее извлечённых `samples`;
  - `previous_error` появляется при повторной попытке, если предыдущий селектор от модели не прошёл парсинг CSS.

Как только колбэк возвращает валидные CSS-селекторы, извлечение выполняется повторно без ошибок, а `extract_or_repair` возвращает обновлённый объект `Plan`, готовый к экспорту через `res.plan.to_python()`.

## Системный промпт для вашей модели

```markdown
Вы чините сломанные CSS-селекторы для `oxide_parse`.
На вход подаётся JSON-объект с полями:
- `skeleton`: сжатый HTML целевой области (`scope`: `"container"` или `"page"`).
- `fields`: список сломанных полей, каждое содержит `key`, старый `css`, `fingerprint` (старые тег, атрибуты, путь и `samples` прежних значений) и необязательное поле `previous_error`, если ваш прошлый CSS имел невалидный синтаксис.

Правила:
1. Верните ТОЛЬКО валидный JSON-объект вида `{key: new_css_selector}`. Пропустите ключ, если данных действительно нет в `skeleton`.
2. Используйте только стандартные CSS-селекторы (теги, `#id`, `.class`, `[attr=val]`, `>`, ` `, `:nth-child()`, `:not()`, `:scope`).
3. НИКОГДА не используйте нестандартный синтаксис вроде `::text`, `::attr(...)`, `:contains-text(...)` или XPath.
4. Предпочитайте стабильные семантические атрибуты (`data-testid`, `itemprop`, `aria-label`, семантические классы) вместо хрупких хешированных классов или длинных цепочек `nth-child`.
5. Если присутствует `previous_error`, исправьте именно ту синтаксическую ошибку, которая в нём указана.
```

## Подключение в Python

```python
import json

SYSTEM_PROMPT = "..."  # системный промпт выше

def ask_llm(batch: dict) -> dict[str, str]:
    payload = {
        "scope": batch["scope"],
        "skeleton": batch["skeleton"],
        "fields": [
            {k: f[k] for k in ("key", "css", "fingerprint", "previous_error") if k in f}
            for f in batch["fields"]
        ],
    }
    raw = your_llm_call(system=SYSTEM_PROMPT, user=json.dumps(payload, ensure_ascii=False))
    return json.loads(raw)

res = plan.extract_or_repair(html, repair_batch=ask_llm)
if res.repaired:
    with open("schema.py", "w", encoding="utf-8") as f:
        f.write(res.plan.to_python())
```
