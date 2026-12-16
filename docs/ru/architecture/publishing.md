# Публикация на PyPI

Workflow `.github/workflows/publish.yml` собирает релизные/полные колёса (`wheel`) и исходный дистрибутив (`sdist`). Отправка тега вида `v<version>` в приватный исходный репозиторий запускает сборки, тесты и публикацию на PyPI. Тег должен совпадать с `[project].version` в `pyproject.toml`. Ручной запуск workflow из ветки собирает и тестирует артефакты без публикации.

## Платформы

| ОС | Архитектуры | Тег wheel |
|---|---|---|
| Linux glibc 2.17+ | x86_64, aarch64 | manylinux2014 |
| Linux musl 1.2+ / Alpine | x86_64, aarch64 | musllinux_1_2 |
| macOS | Intel x86_64, Apple Silicon arm64 | отдельный wheel для каждой архитектуры |
| Windows | x86_64, ARM64 | MSVC wheel |

Колёса собираются под PyO3 `abi3-py310` для переносимости на CPython 3.10+ (CPython 3.9 по-прежнему поддерживается через сборку из исходников или опциональную фичу `abi3-py39`). Maturin встраивает минимальную целевую версию развёртывания macOS (для ARM64 требуется macOS 11+). На каждой платформе устанавливается собранный wheel и запускается набор тестов Python; `musllinux` проверяется в Alpine, тесты Rust и сборка wheel из `sdist` выполняются перед публикацией, а колёса для Linux тестируются на CPython 3.10 и 3.14 (сборки из исходников на CPython 3.9 проверяются в CI). PyPy и free-threaded CPython требуют отдельной поддержки.

## API-токен и доверенная публикация

Предпочтительный способ — PyPI Trusted Publishing (OIDC): настройте окружение `pypi` в GitHub Actions и издателя в настройках проекта PyPI (долгоживущий токен не требуется). Если же в GitHub Secrets задан `PYPI_API_TOKEN`, `publish.yml` автоматически использует его. При локальном хранении токена создайте API-токен PyPI с областью действия `oxide-parse` в `.secrets/pypi-token.txt` (исключён из git и архивов maturin; доступ на папку ограничен только владельцем с отключённым наследованием прав). GitHub Actions читает секрет репозитория `PYPI_API_TOKEN`.

Установите и авторизуйте GitHub CLI, затем выполните из корня репозитория:

```powershell
winget install GitHub.cli
gh auth login
./scripts/configure_pypi_secret.ps1
```

Скрипт передаёт токен в GitHub CLI через stdin без вывода на экран. В качестве альтернативы настройте `PYPI_API_TOKEN` в разделе **GitHub -> Settings -> Secrets and variables -> Actions**.

## Выпуск версии

Используйте серию 0.9. Версии Python `0.9.1.10` соответствует версия Cargo `0.9.1+10`. Проверка публикации отклонит версию без начального нуля. Перед сменой серии пересмотрите эту проверку.

Обновите версию в `pyproject.toml`, `python/oxide_parse/__init__.py`, манифестах Cargo, lock-файлах и этом документе, затем сделайте коммит и поставьте тег:

```powershell
git push origin main
git tag v0.9.1.10
git push origin v0.9.1.10
```

Публикация запускается после успешного прохождения всех сборок под платформы и тестовых заданий.

## Двуязычный сайт документации (GitHub Pages)

Workflow `.github/workflows/docs.yml` проверяет все примеры в Markdown (`pytest tests/test_docs_examples.py`) и собирает двуязычный сайт MkDocs Material EN/RU (`mkdocs build --strict`). Деплой на `https://m-16gt.github.io/oxide_parse/` выполняется только из публичного зеркала по тегам релиза (`v*`) или вручную, чтобы сайт всегда соответствовал выпущенной версии на PyPI (`pip install oxide-parse==0.9.1.10`).

В панели **About** публичного репозитория на GitHub укажите URL сайта: `https://m-16gt.github.io/oxide_parse/`.

Ссылки: [распространение через maturin](https://www.maturin.rs/distribution), [руководство PyPA по публикации релизов с помощью GitHub Actions](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/).
