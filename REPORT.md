# Dormeow — доказательства по DevOps

Проверенная сборка приложения — `61939c38ee626a055a2a01490c5a1f9986dc28f4`. Критерии взяты из [плана реализации](docs/07_IMPLEMENTATION_PLAN.md).

| № | Требование | Статус | Реализация и доказательство |
|---|---|---|---|
| 1 | Публичный GitHub-репозиторий | PASS | GitHub API без авторизации вернул `visibility: public`. [Репозиторий](https://github.com/akomite/Dormeow) |
| 2 | Защита секретов | PASS | Правила для `.env`, окружения, кэша и резервных копий подтверждены. Эти пути отсутствуют в индексе. Аудит истории по именам файлов и сигнатурам приватных ключей, токенов GitHub и ключей доступа AWS дал 0 совпадений. Workflow использует встроенный `secrets.GITHUB_TOKEN`. Аудит ограничен проверенными форматами. [Правила](.gitignore), [workflow](.github/workflows/release.yml) |
| 3 | README с запуском | PASS | По инструкции собран и запущен отдельный Compose-проект с миграциями и мониторингом. [README](README.md), [воспроизведение](infra/load/README.md) |
| 4 | Как минимум два HTTP endpoint | PASS | На тестовом Nginx `GET /health` → HTTP 200 с `{"status":"ok"}`; `GET /openapi.json` → HTTP 200 с OpenAPI 3.1.0. [Compose](compose.yaml), [контракт](docs/04_API.yaml) |
| 5 | CI по push и PR в main | PASS | Подтверждены успешные события обоих типов на PR-13 и его merge-коммите. [Workflow](.github/workflows/ci.yml), [pull request](https://github.com/akomite/Dormeow/actions/runs/49126206678), [push](https://github.com/akomite/Dormeow/actions/runs/49127995051) |
| 6 | Ruff и ESLint | PASS | Обе проверки входят в успешный CI проверенной сборки. Ruff также выполнен локально для нового сценария. [CI](https://github.com/akomite/Dormeow/actions/runs/49127995051) |
| 7 | Dockerfile и Compose | PASS | `config --quiet`, сборка и `up -d --no-build --wait` завершились успешно. Миграции завершились с кодом 0. [Backend](backend/Dockerfile), [frontend](frontend/Dockerfile), [Compose](compose.yaml) |
| 8 | Версионированный артефакт | PASS | Образы 0.1.0 с Git SHA экспортированы в архив, архив загружен обратно, image ID совпали. Локальный путь — `%TEMP%/dormeow-pr14-images/` и имя файла из манифеста. [Image ID и SHA-256 архива](docs/evidence/pr14/images.json), [команды](infra/load/README.md#локальный-экспорт-образов) |
| 9 | Prometheus и Grafana | PASS | Grafana загрузила 7 панелей. Запрос через её источник Prometheus вернул 30,36 запроса/с на живом прогоне. [Снимок Grafana](docs/evidence/pr14/grafana.png), [инструкция эксплуатации](docs/08_OPERATIONS.md) |
| 10 | Нагрузочный тест | PASS | Реальный 12-минутный прогон с 20 VU. 18 170 запросов за стабильные 10 минут, REST p95 31 мс, login p95 47 мс, WS 120/120 событий. Сохранены 532 HTTP 429 стабильной фазы и ограничения измерения WS. [Методика и результаты](docs/09_LOAD_TEST_REPORT.md), [сценарий Python](infra/load/README.md) |

## Архитектура

Nginx отдаёт React и проксирует HTTP API и WebSocket в модульный монолит FastAPI. Один Uvicorn worker обслуживает AUTH (включая профили), FINANCE и QUOTES. Один экземпляр PostgreSQL содержит отдельные `dormeow_auth`, `dormeow_finance`, `dormeow_quotes` с независимыми ролями, подключениями и миграциями. Финансовые операции идут через HTTP. Получив `finance.updated` по WS, клиент перечитывает данные через REST. Prometheus собирает метрики приложения, Grafana читает их через настроенный источник. [Архитектура](docs/02_ARCHITECTURE.md)

## Демонстрация

1. Открыть репозиторий и успешные CI-запуски из строки 5.
2. Собрать образы, проверить идентификаторы и поднять отдельный Compose-проект по инструкции.
3. Открыть приложение, вызвать `/health` и `/openapi.json`.
4. Открыть дашборд Dormeow Operations в Grafana и запустить задокументированное нагрузочное испытание.
5. Сравнить клиентские показатели, число ошибок и доставку WS с метриками в Grafana.

## Дополнительные требования и ограничения

- **Покрытие backend — FAIL.** Unit pytest прошёл 72 теста. Coverage показал 63,11% строк `backend/app`, порог SRS — 80%. [Методика и пробелы](docs/09_LOAD_TEST_REPORT.md)
- **DEC-06.** Безопасное эксплуатационное восстановление при утрате исходной БД остаётся открытым. Синтетическое испытание PR-13 проверяло restore в изолированной среде. [Эксплуатация](docs/08_OPERATIONS.md)
- **GHCR.** API GitHub вернул 0 запусков release workflow, удалённых Git-тегов нет. Анонимный запрос манифестов обоих образов `v0.1.0` вернул `denied`. Публикация и получение релиза из реестра остаются непроверенными. [Workflow](.github/workflows/release.yml)
- **Backup scheduling.** Конфигурации systemd и Windows Task Scheduler подготовлены. Регулярное выполнение в эксплуатации остаётся непроверенным. [Эксплуатация](docs/08_OPERATIONS.md)
- **Доступность.** Ручной аудит со скринридером остаётся отдельной проверкой. [Спецификация UI](docs/06_UI_SPEC.md)
