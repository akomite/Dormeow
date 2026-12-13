# Нагрузочный сценарий Dormeow

`run.py` реализует предусмотренный планом PR-14 эквивалент JMeter.
Python 3.12 использует зафиксированные `httpx` и `websockets` из
`backend/requirements.lock`. Сценарий работает только с
`http://127.0.0.1:8014` и проектом Compose `dormeow-load-*`, метку контейнера
и проброс порта проверяет перед подготовкой данных.

## Стенд

Запустите из корня. При повторе выберите **новое** имя проекта, чтобы
сохранить тома предыдущего прогона. Порт 8014 должен быть свободен.

```powershell
$project = "dormeow-load-pr14"
$env:DORMEOW_HTTP_PORT = "8014"
$env:AUTH_ALLOWED_ORIGIN = "http://127.0.0.1:8014"
$env:DORMEOW_GRAFANA_PORT = "3004"
$env:GRAFANA_ADMIN_PASSWORD = [guid]::NewGuid().ToString("N")
$env:DORMEOW_BACKEND_IMAGE = "dormeow-backend:pr14-local"
$env:DORMEOW_FRONTEND_IMAGE = "dormeow-frontend:pr14-local"
docker compose --env-file .env.example -p $project --profile monitoring config --quiet
docker compose --env-file .env.example -p $project build
docker compose --env-file .env.example -p $project run --rm -T backend python -m backend.app.quotes.cli init-new
docker compose --env-file .env.example -p $project --profile monitoring up -d --no-build --wait
docker compose --env-file .env.example -p $project --profile monitoring ps -a
```

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock
$revision = git rev-parse HEAD
$results = Join-Path $env:TEMP ("dormeow-load-" + [guid]::NewGuid().ToString("N"))
.\.venv\Scripts\python.exe -u infra/load/run.py --project $project --revision $revision --output $results
```

Скрипт регистрирует 20 синтетических аккаунтов офлайн через существующий
application service. Оператор создаётся одноразовым AUTH CLI, одобрение
идёт через тот же CLI с проверкой административных полномочий.
Пароли передаются через stdin, остаются в памяти и не попадают в
артефакты. Публичная регистрация не нагружается и её лимиты сохраняются.
Профиль создаётся через REST с cookie, CSRF и Origin. До старта таймера
`/auth/me` подтверждает все 20 уникальных ACTIVE complete аккаунтов.

Фазы измеряются по одному монотонному таймеру. Старты потоков разнесены
на 3 секунды, на минуте 1 работают все 20. На минуте 11 начинается
снижение до нуля. Steady-state занимает интервалы [60 с, 660 с).
Подготовка аккаунтов и профилей вынесена за пределы этих окон.
HTTP-запрос относится к фазе по времени его отправки, включая запросы,
чьи ответы пересекли границу фазы. Запросы смешанного прогона разделены
паузами, имитирующими время на действия пользователя.

Каждый пользователь периодически проходит вход и читает профиль,
каталог, карточку соседа, пары, историю, архив и цитату дня. Для финансовых
записей у каждого пользователя своя направленная пара в кольце
из 20 участников. Это позволяет выполнить погашение по версии и
знаковому балансу из реального ответа. Отмена применена к только что
созданному собственному долгу. Цитатные записи создаются, правятся и
удаляются создателем. Каждый новый финансовый запрос получает отдельный
UUID. Неуспешные мутации записываются в статистику. Автоматических
повторов мутаций в сценарии нет. Бизнес-конфликты намеренно не провоцируются.

HTTP-клиент каждого виртуального пользователя держит токен CSRF в своей
памяти для повторных записей с теми же cookies. После login и при HTTP
401/403 токен сбрасывается. Новый токен используется для следующей операции.
В первом прогоне токен запрашивался перед каждой записью. Для сравнения
обоих прогонов сохранены полные распределения HTTP-кодов.

Отдельный WS-сценарий держит по два соединения каждого участника,
сопоставляет `(pair_id, version)`, отправляет 30 финансовых команд и
переподключает одну вкладку. Время получения отмечается клиентским
потоком, ожидающим кадры. Срезы request-to-frame и HTTP-ack-to-frame
используют один локальный таймер. Подтверждение HTTP приходит после commit
и не фиксирует точный commit. Отрицательное значение ack-to-frame
означает, что кадр раньше HTTP-ответа. Пропуски, дубли и поздние события
выведены отдельно. Серверная гистограмма ASGI рассматривается отдельно.
Чтобы повторить только WS-замер, поднимите новый стенд по инструкции
и передайте `--websocket-only` с новым каталогом результатов.

`summary.json` содержит только агрегаты и классы ответа по операциям.
`websocket.json` содержит агрегаты доставки. `monitoring.json` содержит
выборки Prometheus и Docker. Клиентские payload, UUID, токены, пароли и
cookies не записываются. `docker stats` снимает нагрузку контейнеров
раз примерно в 20 секунд. Графики доступны в
`http://127.0.0.1:3004/d/dormeow-operations` под тестовым оператором Grafana.

После прогона остановите только свой тестовый проект:

```powershell
docker compose --env-file .env.example -p $project --profile monitoring stop
```

## Локальный экспорт образов

После сборки в тестовом проекте выполните из корня. Команды ставят теги
на локальные Docker-образы и сохраняют их в один архив.

```powershell
$revision = git rev-parse HEAD
$version = "0.1.0"
$backend = "dormeow-backend:${version}-sha-$revision"
$frontend = "dormeow-frontend:${version}-sha-$revision"
$artifact = Join-Path $env:TEMP "dormeow-$version-$revision.tar"
docker image tag dormeow-backend:pr14-local $backend
docker image tag dormeow-frontend:pr14-local $frontend
docker image inspect --format '{{.Id}}' $backend $frontend
docker image save --output $artifact $backend $frontend
Get-FileHash -Algorithm SHA256 $artifact
docker image load --input $artifact
docker image inspect --format '{{.Id}}' $backend $frontend
```
