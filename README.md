# Dormeow

## Локальный запуск PR-01

Требуется Python 3.12. Выполняйте команды из корня монорепозитория.
В PowerShell используйте `py -3.12` для создания окружения и вызывайте Python из него напрямую.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

В Linux и macOS используйте `python3.12 -m venv .venv` и `.venv/bin/python` вместо Windows-пути.
Переменные окружения для PR-01 не требуются.

Во втором терминале выполните два запроса (в Linux и macOS используйте `curl`).

```powershell
curl.exe -i http://127.0.0.1:8000/health
curl.exe -i http://127.0.0.1:8000/openapi.json
```

- `GET /health` возвращает HTTP 200 и `{"status":"ok"}`, когда HTTP-процесс отвечает. В PR-01 готовность БД не проверяется. В PR-03 этот маршрут будет проверять все три БД и возвращать HTTP 503 при недоступности любой из них.
- `GET /openapi.json` возвращает HTTP 200 и JSON-схему зарегистрированных маршрутов FastAPI.

Согласованные требования и контракты находятся в [docs/](docs/).

## Проверки PR-02

Workflow [Backend CI](.github/workflows/ci.yml) запускается при push в `main`
и при открытии или обновлении pull request в `main`. Каждое задание на Ubuntu
и Windows создаёт отдельное окружение `.venv` под Python 3.12. Через Python
из этого окружения задание устанавливает зависимости из `backend/requirements.lock`,
проверяет их совместимость через `pip check`, затем запускает Ruff и pytest.
Ненулевой код любой команды приводит к сбою задания.

Для локального запуска тех же проверок из корня проекта в PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check backend
.\.venv\Scripts\python.exe -m pytest
```

Если на Windows pytest сообщает об ошибке записи в `.pytest_cache`,
в следующей команде предупреждение о кэше завершит запуск ошибкой:

```powershell
.\.venv\Scripts\python.exe -m pytest -W error::pytest.PytestCacheWarning
```
