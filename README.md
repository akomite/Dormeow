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
