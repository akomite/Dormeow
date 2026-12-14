# Dormeow — доказательства по DevOps

Проверенная для исходной таблицы сборка приложения — `61939c38ee626a055a2a01490c5a1f9986dc28f4`. Базовый релиз `v0.1.0` указывает на `7208b154e1fbd42b0eb38ac5bdde1cf30f4ab8b0`. Критерии взяты из [плана реализации](docs/07_IMPLEMENTATION_PLAN.md). Фактическая приёмка локального экземпляра проведена 14 декабря 2026 года; сведения о её результатах ниже основаны на выводах команд оператора и не заменяют автоматические артефакты CI.

| № | Требование | Статус | Реализация и доказательство |
|---|---|---|---|
| 1 | Публичный GitHub-репозиторий | PASS | GitHub API без авторизации вернул `visibility: public`. [Репозиторий](https://github.com/akomite/Dormeow) |
| 2 | Защита секретов | PASS | Правила для `.env`, окружения, кэша и резервных копий подтверждены. Эти пути отсутствуют в индексе. Аудит истории по именам файлов и сигнатурам приватных ключей, токенов GitHub и ключей доступа AWS дал 0 совпадений. Workflow использует встроенный `secrets.GITHUB_TOKEN`. Аудит ограничен проверенными форматами. [Правила](.gitignore), [workflow](.github/workflows/release.yml) |
| 3 | README с запуском | PASS | По инструкции собран и запущен отдельный Compose-проект с миграциями и мониторингом. [README](README.md), [воспроизведение](infra/load/README.md) |
| 4 | Как минимум два HTTP endpoint | PASS | На тестовом Nginx `GET /health` → HTTP 200 с `{"status":"ok"}`; `GET /openapi.json` → HTTP 200 с OpenAPI 3.1.0. [Compose](compose.yaml), [контракт](docs/04_API.yaml) |
| 5 | CI по push и PR в main | PASS | Подтверждены push в main и PR на Ubuntu/Windows. Интеграционная задача PR-14 запустила 33 теста Compose и прошла порог 80%. [Workflow](.github/workflows/ci.yml), [PR №13](https://github.com/akomite/Dormeow/actions/runs/49133677878), [push](https://github.com/akomite/Dormeow/actions/runs/49127995051) |
| 6 | Ruff и ESLint | PASS | Обе проверки входят в успешный CI проверенной сборки. Ruff также выполнен локально для нового сценария. [CI](https://github.com/akomite/Dormeow/actions/runs/49127995051) |
| 7 | Dockerfile и Compose | PASS | `config --quiet`, сборка и `up -d --no-build --wait` завершились успешно. Миграции завершились с кодом 0. [Backend](backend/Dockerfile), [frontend](frontend/Dockerfile), [Compose](compose.yaml) |
| 8 | Версионированный артефакт | PASS | Образы 0.1.0 с Git SHA экспортированы в архив и проверены повторной загрузкой: [локальные доказательства](docs/evidence/pr14/images.json). Дополнительно релизный тег `v0.1.0` запустил [Publish release images](https://github.com/akomite/Dormeow/actions/runs/49274688624); обе задачи `publish (backend)` и `publish (frontend)` завершились успешно. Оператор скачал оба образа `ghcr.io/akomite/dormeow-{backend,frontend}:v0.1.0` через `docker pull`, получив SHA-256 digest. |
| 9 | Prometheus и Grafana | PASS | Grafana загрузила 7 панелей. Запрос через её источник Prometheus вернул 30,36 запроса/с на живом прогоне. [Снимок Grafana](docs/evidence/pr14/grafana.png), [инструкция эксплуатации](docs/08_OPERATIONS.md) |
| 10 | Нагрузочный тест | PASS | Два 12-минутных прогона с 20 VU. В стабильной фазе 18 170 и 17 390 запросов, HTTP 429 на CSRF сократились с 532 до 0. REST p95 31 → 46 мс, login p95 47 → 63 мс. WS 120/120 в каждом прогоне. [Первый замер](docs/09_LOAD_TEST_REPORT.md), [сравнение](docs/10_CSRF_RETEST.md), [сценарий Python](infra/load/README.md) |

## Архитектура

Nginx отдаёт React и проксирует HTTP API и WebSocket в модульный монолит FastAPI. Один Uvicorn worker обслуживает AUTH (включая профили), FINANCE и QUOTES. Один экземпляр PostgreSQL содержит отдельные `dormeow_auth`, `dormeow_finance`, `dormeow_quotes` с независимыми ролями, подключениями и миграциями. Финансовые операции идут через HTTP. Получив `finance.updated` по WS, клиент перечитывает данные через REST. Prometheus собирает метрики приложения, Grafana читает их через настроенный источник. [Архитектура](docs/02_ARCHITECTURE.md)

## Демонстрация

1. Открыть репозиторий и успешные CI-запуски из строки 5.
2. Собрать образы, проверить идентификаторы и поднять отдельный Compose-проект по инструкции.
3. Открыть приложение, вызвать `/health` и `/openapi.json`.
4. Открыть дашборд Dormeow Operations в Grafana и запустить задокументированное нагрузочное испытание.
5. Сравнить клиентские показатели, число ошибок и доставку WS с метриками в Grafana.

## Приёмка на локальном Windows-хосте — 14 декабря 2026

Результаты ниже воспроизводятся на существующем рабочем экземпляре `dormeow` без публикации портов PostgreSQL во внешнюю сеть:

| Проверка | Результат | Доказательство / граница |
|---|---|---|
| Рабочий Compose | PASS | `docker compose ps`: `backend`, `db`, `frontend` — `healthy`; `curl.exe -i http://127.0.0.1:8000/health` — HTTP 200 и `{"status":"ok"}`. Проверено повторно после DR-тестов. |
| Внешний клиент через Tailscale Serve | PASS — ручной smoke | На телефоне открыта HTTPS-страница Dormeow; после настройки origin вход/использование приложения подтверждены оператором. TLS/WSS-проверки включены в [PR №14](https://github.com/akomite/Dormeow/pull/14). PR на момент подготовки документа **открыт и не объединён с `main`**; реальное поведение рабочего хоста не означает, что оно уже вошло в релизный тег. |
| Согласованная резервная копия | PASS — два комплекта | `python infra/backup/backup.py verify` подтвердил оба комплекта, созданные 14 декабря 2026: `20261214T104944304873Z-e59667f6` и `20261214T105559428957Z-ddfd979a`. Копируются PostgreSQL и журнал удалённых цитат. Содержимое копий не публикуется в GitHub. |
| Запуск копирования из Windows Task Scheduler | PASS — ручной запуск задания | Второй комплект появился после ручного запуска задания планировщика; он также прошёл `verify`. Ежедневное выполнение по расписанию в 03:00 ещё не наблюдалось; проверять результат следующих плановых запусков отдельно. |
| Disaster Recovery — синтетический стенд | PASS — 4 теста | `test_release_proxy_and_dashboard`, `test_real_dump_restore_and_two_process_crash_windows`, `test_missing_or_corrupt_journal_blocks_quotes_and_readiness` прошли в первом прогоне. `test_coherent_backup_restore_and_failure` прошёл отдельно с `--basetemp`, после устранения локального `WinError 5` на системной папке pytest. Все четыре сценария подтверждены, но не одним непрерывным успешным прогоном. |
| Release workflow | PASS | [Запуск `v0.1.0`](https://github.com/akomite/Dormeow/actions/runs/49274688624): обе задачи публикации успешны. |
| GHCR pull | PASS — ручная проверка | `docker pull ghcr.io/akomite/dormeow-backend:v0.1.0` → `sha256:03d13cf01fff4ed053232121cd066b527ac1ab9000f44a3a6d8e3b1e40aa62c1`; frontend → `sha256:298308407cbc1d12866dc1791a7e3101bbedfe996eb22de6daddb44d502ba835`. Рабочие контейнеры на образы GHCR не переключались. |

Для восстановления синтетического стенда использовались изолированные Compose-проекты и новые тома. Рабочая база и каталоги резервного копирования не использовались как тестовые цели.

### Краткий сценарий демонстрации

1. Показать GitHub CI и [успешный релиз `v0.1.0`](https://github.com/akomite/Dormeow/actions/runs/49274688624), затем оба загруженных образа `docker image ls ghcr.io/akomite/dormeow*`.
2. На работающем хосте выполнить `docker compose ps` и `curl.exe -i http://127.0.0.1:8000/health`. Продемонстрировать интерфейс с телефона через приватный Tailscale Serve; не показывать содержимое `.env` или сессионные cookie.
3. Показать `python infra/backup/backup.py verify <путь-к-комплекту>` для резервной копии, состояние задания Task Scheduler и его последний результат.
4. Показать вывод пройденных DR-тестов; объяснить, что это испытание синтетических данных, а не восстановление продуктивной БД после полной утраты носителя.
5. Продемонстрировать графики `Dormeow · Operations` в Grafana и отчёт о нагрузочных испытаниях.

## Дополнительные требования и ограничения

- **Покрытие backend — PASS.** Для всех 2 182 исполняемых строк `backend/app` замер дал 63,11% в unit pytest, 94,13% в процессах Compose и 95,23% при объединении исполненных строк. Порог 80% пройден в CI. [Методика](docs/10_CSRF_RETEST.md#покрытие), [отчёты CI](https://github.com/akomite/Dormeow/actions/runs/49133677878/artifacts/16684980849)
- **DEC-06.** Безопасное эксплуатационное восстановление при утрате исходной БД остаётся открытым. Синтетическое испытание PR-13 проверяло restore в изолированной среде. [Эксплуатация](docs/08_OPERATIONS.md)
- **GHCR — PASS.** После исходного аудита выполнен релизный запуск `v0.1.0`: обе публикации успешны, оба образа скачаны из реестра. [Workflow run](https://github.com/akomite/Dormeow/actions/runs/49274688624)
- **Backup scheduling.** Ручной запуск созданного задания Windows Task Scheduler привёл к созданию второго проверенного комплекта; выполнение по фактическому ежедневному расписанию ещё не подтверждено. [Эксплуатация](docs/08_OPERATIONS.md)
- **Доступность.** Ручной аудит со скринридером остаётся отдельной проверкой. [Спецификация UI](docs/06_UI_SPEC.md)

- **Ветка HTTPS/WSS.** [PR №14](https://github.com/akomite/Dormeow/pull/14) проходит CI, но на момент фиксации отчёта остаётся открытым. Тег `v0.1.0` не включает этот PR. Перед переносом на другой хост нужно отдельно объединить и выпустить HTTPS-исправление.
