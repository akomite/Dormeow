# Dormeow

## Локальный запуск

Требуются Docker Engine и Docker Compose. Из корня репозитория скопируйте
`.env.example` в `.env`, если своего файла ещё нет. Перед первым запуском задайте
разные локальные пароли. Значения в примере предназначены для демонстрации.
При использовании символов `$` и `#` в Compose dotenv задавайте значение в одинарных кавычках.

```powershell
Copy-Item .env.example .env
docker compose config --quiet
docker compose up -d --build
docker compose ps -a
curl.exe -i http://127.0.0.1:8000/health
curl.exe -i http://127.0.0.1:8000/openapi.json
docker compose down
```

PostgreSQL работает одним контейнером без опубликованного порта. API слушает
`127.0.0.1` на порту `DORMEOW_HTTP_PORT` и запускает один Uvicorn worker.
`GET /health` выполняет запрос во всех трёх БД с правами приложения.
Ожидаемые ответы — HTTP 200 с `{"status":"ok"}` или HTTP 503 с
`{"status":"unavailable"}`. `/openapi.json` доступен независимо от состояния БД.

Volume `postgres-data` сохраняется после `docker compose down`.
Скрипт первого запуска создаёт `dormeow_auth`, `dormeow_finance`, `dormeow_quotes`
и отдельные учётные записи приложения и миграций для каждой базы. На
существующем volume скрипт повторно не запускается. Изменение паролей в
`.env` требует соответствующего изменения ролей в PostgreSQL.

## Миграции и диагностика

При старте Compose ждёт готовности PostgreSQL по TCP. Сервис `migrate` применяет
три независимые цепочки Alembic, после чего запускается backend. Для ручной проверки
текущих ревизий и применения миграций:

```powershell
docker compose run --rm migrate alembic -n auth current
docker compose run --rm migrate alembic -n finance current
docker compose run --rm migrate alembic -n quotes current
docker compose run --rm migrate
docker compose ps -a
docker compose logs --tail 50 db migrate backend
```

После успешного запуска `migrate` отображается как `Exited (0)`. При HTTP 503
проверьте состояние `db` и совпадение паролей приложения в `.env` с паролями
ролей, созданных на существующем volume. Публикуйте только выдержки из логов
без секретов и личных данных.

## Локальные проверки и CI

Требуется Python 3.12. Workflow [Backend CI](.github/workflows/ci.yml) запускается
на push в `main` и на pull request в `main`. На Ubuntu и Windows он устанавливает
закреплённые зависимости в отдельный venv, проверяет их через `pip check` и запускает
Ruff и pytest. Для этих проверок Docker не требуется.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check backend
.\.venv\Scripts\python.exe -m pytest
```

В Linux и macOS используйте `python3.12 -m venv .venv`, `.venv/bin/python`
и `curl` без суффикса `.exe`. Чтобы выявить ошибку записи pytest в кэш на Windows,
запустите `python -m pytest -W error::pytest.PytestCacheWarning` через Python из venv.

Интеграционные тесты запускаются отдельно при доступном Docker Engine.
Они используют новый Compose-проект, случайный локальный порт, отдельный volume
и демонстрационные пароли из `.env.example`. После тестов удаляются ресурсы
только этого тестового проекта.

```powershell
.\.venv\Scripts\python.exe -m pytest -v backend/integration
```

Тесты проверяют три миграции, таблицы и локальные внешние ключи, изоляцию ролей,
HTTP 200/503 при отключении и восстановлении одной БД, доступность OpenAPI
и сохранность синтетической записи после перезапуска и пересоздания PostgreSQL.

Согласованные требования и контракты находятся в [docs/](docs/).
