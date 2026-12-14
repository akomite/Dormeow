# Dormeow

## Frontend

Из корня репозитория, с Node.js 22.12+ и npm:

```sh
cd frontend
npm ci
npm run dev
```

Откройте http://127.0.0.1:5173. Вход, регистрация, профиль и каталог используют
локальный backend. Перед запуском Compose задайте в его окружении
`AUTH_ALLOWED_ORIGIN=http://127.0.0.1:5173`. Vite проксирует `/api` и
`/assets/avatars` на `http://127.0.0.1:8000`. Для другого порта задайте
`DORMEOW_FRONTEND_BACKEND` в окружении процесса Vite.
После регистрации пользователь явно входит в аккаунт. Оператор одобряет заявку
через AUTH CLI, после чего пользователь проверяет статус и заполняет профиль.
Язык и тема хранятся в браузере. Из раздела «Долги» доступны список пар,
история, создание долга, полное погашение и отмена операций с разрешением сервера.
В «Цитатах» доступен общий архив с пагинацией и редактированием или удалением
согласно правам в ответе API. Главная и профиль пользователя читают цитаты
из REST. Если результат добавления неизвестен, проверьте архив перед повторной
отправкой.
Для публикации статической сборки настройте возврат `index.html` для маршрутов
интерфейса, прокси API и WebSocket upgrade для `/ws/v1/finance` на том же origin.
При временном сбое WebSocket переподключается, пока действует сессия и браузер
в сети. Задержка растёт до 30 секунд со случайным разбросом. Видимая вкладка
сверяет активные финансовые запросы через REST каждые 30 секунд.
При неизвестном результате финансовой команды кнопка повтора отправляет тот же
UUID и параметры. Команда хранится в памяти текущей вкладки до результата
или завершения сессии. После перезагрузки сначала проверьте историю пары,
прежде чем создавать новую команду.

```sh
npm run lint
npm run typecheck
npm test
npm run build
npm run generate:api
```

Генерация типов читает `docs/04_API.yaml`. CI устанавливает зависимости из lock-файла
и проверяет lint, типы, тесты и сборку на Ubuntu и Windows.
После сборки можно выполнить `npm run test:browser`. Укажите путь к Edge или Chromium
в `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` либо установите Chromium через `npx playwright-core install chromium`.
Сочетания цветов и пороги описаны в [отчёте доступности](frontend/ACCESSIBILITY.md).

Для браузерной проверки с реальным API запустите отдельный тестовый Compose
из корня. Пример для PowerShell с демонстрационной конфигурацией и случайным
ключом CSRF:

```powershell
$env:DORMEOW_HTTP_PORT = "8010"
$env:AUTH_ALLOWED_ORIGIN = "http://127.0.0.1:4173"
$env:AUTH_CSRF_SECRET = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
docker compose --env-file .env.example -p dormeow-pr10 run --build --rm backend python -m backend.app.quotes.cli init-new
docker compose --env-file .env.example -p dormeow-pr10 up -d --wait
docker compose --env-file .env.example -p dormeow-pr10 exec backend python -m backend.app.auth.cli bootstrap-admin pr10_operator
```

Выполните `bootstrap-admin` один раз для нового тестового тома. Задайте
`DORMEOW_PR10_TEST_ADMIN_PASSWORD` в окружении процесса теста с паролем
этого тестового оператора, затем из `frontend/` выполните:

```powershell
$env:DORMEOW_FRONTEND_BACKEND = "http://127.0.0.1:8010"
npm run build
npm run test:browser -- --live
```

Тест создаёт синтетические аккаунты и цитату в отдельном проекте Compose.
При повторном запуске сразу после прогона лимит регистраций может вернуть 429.
В этом случае дождитесь окончания окна или перезапустите только тестовый backend
командой `docker compose --env-file .env.example -p dormeow-pr10 restart backend`.
Из корня остановите проект командой `docker compose --env-file .env.example -p dormeow-pr10 down`.

Для browser-проверки FINANCE используйте те же команды запуска Compose с проектом
`dormeow-pr11`, портом `8011` и тестовым администратором `pr11_operator`.
Origin для browser smoke остаётся `http://127.0.0.1:4173`. Из `frontend/`
задайте `DORMEOW_PR11_TEST_ADMIN_PASSWORD` с паролем этого тестового оператора
и выполните:

```powershell
$env:DORMEOW_FRONTEND_BACKEND = "http://127.0.0.1:8011"
npm run build
npm run test:browser -- --finance-live
```

Прогон создаёт пять синтетических аккаунтов и использует реальный REST и
WebSocket в изолированном проекте. Он имитирует потерю HTTP-ответа уже после
commit и убеждается, что повтор команды сохраняет ключ и payload.

Для браузерной проверки QUOTES используйте отдельный проект Compose
`dormeow-pr12` на порту `8012` с новым тестовым томом и оператором
`pr12_operator`. Origin для smoke остаётся `http://127.0.0.1:4173`.
Задайте пароль тестового оператора в `DORMEOW_PR12_TEST_ADMIN_PASSWORD`
и выполните из `frontend/`:

```powershell
$env:DORMEOW_FRONTEND_BACKEND = "http://127.0.0.1:8012"
npm run build
npm run test:browser -- --quotes-live
```

Сценарий создаёт тестовые аккаунты и покрывает создание, редактирование,
удаление, права автора и создателя, цитату дня и фильтр по автору.

## Локальный релиз

Требуются Docker Engine и Docker Compose. Из корня репозитория скопируйте
`.env.example` в `.env`, если своего файла ещё нет. Перед первым запуском задайте
разные локальные пароли. Значения в примере предназначены для демонстрации.
При использовании символов `$` и `#` в Compose dotenv задавайте значение в одинарных кавычках.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose config --quiet
docker compose build
# Следующая команда только для заведомо нового проекта с пустыми томами.
docker compose run --rm backend python -m backend.app.quotes.cli init-new
docker compose up -d --build
docker compose ps -a
curl.exe -i http://127.0.0.1:8000/
curl.exe -i http://127.0.0.1:8000/health
curl.exe -i http://127.0.0.1:8000/openapi.json
docker compose down
```

Запускайте `init-new` только перед первым запуском заведомо нового проекта.
После инициализации сохраняйте том журнала и при обычном запуске переходите
к `up`. Данные восстановленного или неизвестного происхождения требуют
проверки по процедуре DEC-06.

SPA и API доступны через Nginx на `127.0.0.1:DORMEOW_HTTP_PORT`.
Backend запускает один Uvicorn worker, а PostgreSQL работает одним
контейнером без опубликованного порта.
`GET /health` выполняет запрос во всех трёх БД с правами приложения.
Ожидаемые ответы — HTTP 200 с `{"status":"ok"}` или HTTP 503 с
`{"status":"unavailable"}`. `/openapi.json` доступен независимо от состояния БД.

Volume `postgres-data` сохраняется после `docker compose down`.
Скрипт первого запуска создаёт `dormeow_auth`, `dormeow_finance`, `dormeow_quotes`
и отдельные учётные записи приложения и миграций для каждой базы. На
существующем volume скрипт повторно не запускается. Изменение паролей в
`.env` требует соответствующего изменения ролей в PostgreSQL.

Обновление, GHCR, запуск профиля `monitoring`, ежедневное копирование и
изолированная проверка восстановления описаны в [руководстве по эксплуатации](docs/08_OPERATIONS.md).

### HTTPS через Tailscale Serve

1. На хосте Docker подключите Tailscale к своему tailnet и включите HTTPS-сертификаты в его настройках. Подключите телефон к тому же tailnet и проверьте, что правила доступа разрешают ему HTTPS к хосту.
2. Проверьте существующий маршрут командой `tailscale serve status`. Для новой настройки опубликуйте корневой маршрут локального Nginx:

   ```powershell
   tailscale serve --bg --https=443 http://127.0.0.1:8000
   tailscale serve status
   ```

   Адрес, указанный в выводе Serve, используйте в браузере и в `.env`. Например:

   ```dotenv
   DORMEOW_HTTP_PORT=8000
   AUTH_ALLOWED_ORIGIN=https://example-host.example-tailnet.ts.net
   AUTH_CSRF_SECRET=<ваш-случайный-секрет>
   ```

   Укажите origin целиком, без пути или завершающего слеша. Для нового секрета используйте `openssl rand -hex 32` и сохраните результат только в локальном `.env`. Если HTTPS-секрет уже настроен, сохраняйте его при обновлении. Оставьте существующие пароли и тома PostgreSQL и журнала.

3. Из того же каталога и с тем же именем Compose-проекта, где работает экземпляр, примените конфигурацию:

   ```powershell
   docker compose config --quiet
   docker compose up -d --build --wait
   docker compose ps
   ```

   Serve завершает TLS и пересылает HTTP только на loopback. Nginx сохраняет внешнюю схему, а backend принимает её только от контейнера `frontend` и для хоста из `AUTH_ALLOWED_ORIGIN`. Схема WSS проверяется при upgrade. Сессионная и гостевая CSRF-cookie на HTTPS имеют флаги `Secure` и `HttpOnly`. Ограничения частоты используют адрес непосредственного соединения с backend.

4. С устройства в tailnet проверьте `/health` (200) и `/metrics` (404). На тестовых аккаунтах проверьте регистрацию, одобрение через AUTH CLI, вход и заполнение профиля. Откройте FINANCE у обоих участников и создайте долг. В инструментах разработчика соединение `wss://…/ws/v1/finance` должно получить 101, а у второго участника изменение должно появиться автоматически. В QUOTES создайте цитату и проверьте её в архиве и в блоке цитаты дня.

Serve публикует только Nginx и делает его доступным внутри tailnet. Используйте Serve для этого маршрута, с правами доступа tailnet. Backend и PostgreSQL остаются без опубликованных портов, Grafana привязана к loopback, а Prometheus собирает `/metrics` по внутренней сети. Сохраните привязку Nginx к `127.0.0.1`: она ограничивает доступ к HTTP-входу Serve процессами доверенного хоста. [Документация Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)

Для локального режима верните `AUTH_ALLOWED_ORIGIN=http://127.0.0.1:8000` и примените `docker compose up -d --wait`. Один экземпляр принимает один точный Origin. Если маршрут Serve создавался только для Dormeow, отключите его командой `tailscale serve --https=443 off`.

Автоматическая проверка HTTPS и WSS через локальный TLS-прокси с заголовками Serve включена в Compose CI. Для отдельного запуска с Docker и OpenSSL в `PATH` используйте `python -m pytest -v backend/integration/test_https.py`.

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

## AUTH

Запустите Compose по инструкции выше. Для локальной разработки
`AUTH_ALLOWED_ORIGIN` должен в точности совпадать с origin клиента, включая порт.
При смене `DORMEOW_HTTP_PORT` обновите и origin. Для HTTPS задайте внешний HTTPS
origin и случайный `AUTH_CSRF_SECRET` длиной не менее 32 байт. Для HTTP на loopback
пустое значение создаёт случайный ключ на один запуск, после рестарта получите
новый CSRF-токен. Действующие сессии хранятся в PostgreSQL.

Операции AUTH доступны под `/api/v1/auth`.

| Метод и путь | Результат |
|---|---|
| `GET /csrf` | CSRF-токен для гостя или текущей сессии |
| `POST /register` | `201 Account` со статусом `PENDING`, без cookie сессии |
| `POST /login` | `200 Me` и cookie сессии на 30 суток, в том числе для `PENDING` |
| `GET /me` | Статус аккаунта, собственный профиль при наличии и срок сессии |
| `POST /logout` | `204`, отзыв текущей сессии |
| `POST /change-password` | `204`, отзыв всех сессий после смены пароля |

Клиент хранит cookies и для каждого POST отправляет `Origin` и `X-CSRF-Token`.
После явного входа получите новый токен через `GET /csrf`. Успешная регистрация
оставляет клиента гостем. Ошибки возвращаются в форме `error` с `request_id`.

Лимиты одного worker действуют в памяти. Это 5 попыток регистрации в час на IP,
5 неудачных входов за 15 минут на нормализованный логин и 120 защищённых
запросов в минуту на аккаунт. Дополнительный лимит входа на IP настраивается
через `AUTH_LOGIN_IP_LIMIT` (по умолчанию 30 за 15 минут). При превышении
сервер отвечает `429` с `Retry-After`. При работе за прокси доверяйте заголовкам
переадресации только от адресов доверенного прокси. Счётчики обнуляются при
перезапуске процесса. Очистка сессий запускается при старте и затем раз в час.

### CLI оператора

Разрешайте доступ к Docker и запуску CLI только доверенным операторам.
После применения миграций один раз создайте первого администратора. Команда
запросит новый пароль и подтверждение в интерактивном терминале со скрытым вводом.
Выберите уникальный пароль. Штатный запуск Compose не создаёт администратора.

```powershell
docker compose exec backend python -m backend.app.auth.cli bootstrap-admin my_admin
docker compose exec backend python -m backend.app.auth.cli list-pending --admin my_admin
docker compose exec backend python -m backend.app.auth.cli approve --admin my_admin <user_id>
docker compose exec backend python -m backend.app.auth.cli reject --admin my_admin <user_id>
docker compose exec backend python -m backend.app.auth.cli reset-password --admin my_admin <user_id> --identity-verified
```

В PowerShell замените `<user_id>` UUID из списка заявок или учётной записи.
Команды модерации запрашивают пароль действующего администратора. Перед сбросом
проверьте личность пользователя принятым оператором способом, затем укажите
`--identity-verified`. Передайте временный пароль по защищённому каналу.

### Интеграционные проверки AUTH

Тесты создают отдельный проект Compose с временным volume.

```powershell
.\.venv\Scripts\python.exe -m pytest -v backend/integration/test_auth.py
```

## Профили и каталог

| Метод и путь | Доступ и ответ |
|---|---|
| `PUT /api/v1/profiles/me` | `ACTIVE` с действующей сессией, `Origin` и `X-CSRF-Token`. Возвращает сохранённый `Profile` |
| `GET /api/v1/avatars` | `ACTIVE`, включая аккаунт без профиля. Возвращает ключи и URL готовых файлов |
| `GET /api/v1/users` | `ACTIVE` с профилем. Каждый элемент содержит `id`, `display_name` и `avatar_key` |
| `GET /api/v1/users/{user_id}` | `ACTIVE` с профилем. Возвращает доступный `Profile` по UUID |

PUT целиком заменяет профиль. Передавайте `display_name`, `phone` и `bank_name`
при каждом запросе. Телефон с префиксом `+7` или `8` нормализуется до
`+7XXXXXXXXXX`. Корпус и квартира хранятся отдельными строками, поэтому
`2А` и `0512` сохраняются без преобразований. Опущенные и пустые адресные
поля очищаются. Чтобы при редактировании сохранить текущий аватар, опустите
`avatar_key`. После сохранения `GET /api/v1/auth/me` возвращает актуальный
профиль и `profile_completed: true`.

Временный каталог включает две нейтральные пиктограммы `cat_01` и `cat_02`.
При создании по умолчанию выбирается `cat_01`. Файлы доступны по URL из
каталога. Окончательный визуальный набор подлежит утверждению.

Для интеграционных проверок профилей на отдельном Compose-проекте выполните
`python -m pytest -v backend/integration/test_profiles.py` через Python из venv.

## FINANCE

Все маршруты находятся под `/api/v1/finance`. Доступ требует действующей
сессии и заполненного профиля `ACTIVE`. История доступна только участникам
соответствующей пары.

| Метод и путь | Ответ |
|---|---|
| `GET /pairs` | Страница пар с балансом относительно вызывающего пользователя |
| `GET /pairs/{pair_id}` | Баланс и версия пары |
| `GET /pairs/{pair_id}/operations` | Страница видимой истории и согласованный снимок пары |
| `POST /debts` | `201 MutationReceipt` после записи долга |
| `POST /pairs/{pair_id}/settlements` | `201 MutationReceipt` после полного погашения |
| `POST /operations/{operation_id}/cancel` | `200 MutationReceipt` после отмены |

Для POST отправляйте `Origin`, `X-CSRF-Token` и UUID в `Idempotency-Key`.
Повтор после потерянного ответа использует тот же ключ и тело. Для
погашения передайте `expected_version` и знаковый `expected_balance` из
снимка текущего пользователя десятичными строками. При `FINANCE_STATE_CHANGED`
перечитайте состояние и подтвердите его с новым ключом. Баланс считается по
действующей истории, а отмена сохраняет исходные строки и связи в базе.

Два списочных маршрута принимают `limit` от 1 до 100 и `cursor`. Передавайте
`next_cursor` из предыдущего ответа без преобразований. Если история
изменилась и сервер вернул `CURSOR_STALE`, начните с первой страницы.
Курсоры подписаны. При перезапуске с временным локальным CSRF-ключом
получите новую первую страницу.

Очередь работает в одном Uvicorn worker. После первой команды по паре она
собирает запросы 20 мс. При освобождении пары выбирается первая из уже
ожидающих команд. Утверждённый порядок DEC-08 фиксирует имя при постановке,
сравнивает его в Unicode NFC без учёта регистра, ставит «ё» сразу после «е»
и применяет кодовые точки к остальным символам. При равном имени сравниваются
логин и затем порядок постановки. Права перепроверяются под блокировкой пары.
AUTH и FINANCE используют отдельные транзакции. Публикация вызывается после
commit новой мутации.

Интеграционные тесты FINANCE запускаются в отдельном Compose-проекте командой
`python -m pytest -v backend/integration/test_finance.py` через Python из venv.

### WebSocket FINANCE

`/ws/v1/finance` открывается с точным `AUTH_ALLOWED_ORIGIN` и сессионной cookie
`dormeow_session`. При HTTPS используйте WSS и передавайте схему через
доверенный прокси. Вкладка открывает одно соединение для всех своих пар.
После commit сервер отправляет участникам только `type`, `pair_id` и
десятичную строку `version`. Клиентские сообщения закрывают соединение с `1008`.

Начальная конфигурация для проверки предусматривает проверку сессии раз в
5 секунд и на границе срока действия, 100 ожидающих событий на вкладку,
транспортные ping и timeout по 20 секунд. Перед каждой отправкой сервер
повторно проверяет сессию, профиль и принадлежность паре. Коды закрытия
`4401`, `4403`, `1013` и `1012` обозначают соответственно недействительную
сессию, потерю допуска, переполнение очереди вкладки и перезапуск.
Входная очередь маршрутизации в worker ограничена 1000 событиями. При её
переполнении пропущенное уведомление восстанавливается сверкой REST.

REST остаётся источником истины. При открытии и восстановлении соединения
клиент перечитывает список пар и открытые истории. При `finance.updated`
он инвалидирует список и затронутую пару, сравнивает версии как `BigInt`,
игнорирует дубликаты и сбрасывает курсор истории при изменении версии.
При возврате вкладки в фокус клиент сверяет REST. Предложения о
резервной сверке раз в 30 секунд и backoff с jitter описаны в
[контракте WebSocket](docs/04_WEBSOCKET.md). Доставка best effort с одним
worker и реестром в памяти. При потере уведомления финансовая операция
остаётся в PostgreSQL.

Проверка с реальным WebSocket-транспортом и PostgreSQL запускается через
venv командой `python -m pytest -v backend/integration/test_finance_ws.py`.

## QUOTES

Под `/api/v1/quotes` доступны архив с `author_id`, `limit` и `cursor`,
создание цитаты, `GET /daily` и чтение, редактирование и удаление по UUID.
Требуется действующая сессия пользователя `ACTIVE` с заполненным профилем.
Мутации требуют `Origin` и `X-CSRF-Token`. Создатель редактирует текст. Автор
или создатель может удалить запись. Текст хранится и выдаётся как plain text.

Новая цитата сразу становится цитатой дня. APScheduler запускает выбор в
00:00 и 12:00 по Москве. При старте обрабатывается последняя пропущенная
граница. Если выбор уже обновился на этой границе или позже, продвигается
только `last_scheduled_at`. Плановый выбор ищет последнюю цитату в
`[T−12ч, T)`, затем выбирает из более старых, по возможности исключая
предыдущую. Чтение не изменяет состояние.

### Журнал удалений и DEC-06

Volume `quote-journal` хранится отдельно от `postgres-data`. Файл журнала
содержит UUID, фазы, время и хеш предыдущей строки. Файл `head` фиксирует
последнюю синхронизированную строку. При удалении сначала записывается и
синхронизируется `INTENT`, затем PostgreSQL фиксирует перевыбор и удаление,
после чего синхронизируется `COMMITTED`. Известный rollback приводит к
`ABORTED`. Это отдельные записи в двух хранилищах. При неоднозначном commit,
повреждении, пропаже файла или наличии подтверждённо удалённого UUID в БД
QUOTES и readiness отвечают `503` до сверки.

Для долговременного хранения предлагается выделенный защищённый POSIX-том
с поддержкой `fsync`, отдельно от резервных копий PostgreSQL. Храните
неизменяемую внешнюю копию журнала и самый свежий проверенный `head` с
ограниченным доступом. Снимок обеих файловых копий может быть валидным и
устаревшим одновременно, поэтому при восстановлении нужен доверенный
контрольный отпечаток из независимого источника.

Офлайн-процедуру ниже проверяют только в изолированной среде до согласования
DEC-06. Остановите backend. Для незавершённого `INTENT` сверяйтесь только с
подтверждённой исходной БД. Наличие строки означает `ABORTED`, отсутствие
означает `COMMITTED`.

```powershell
docker compose stop backend
docker compose run --rm --no-deps backend python -m backend.app.quotes.cli reconcile-live --original-db
docker compose run --rm --no-deps backend python -m backend.app.quotes.cli checkpoint
# После загрузки старой копии в изолированную БД передайте доверенный отпечаток.
docker compose run --rm --no-deps backend python -m backend.app.quotes.cli restore --expected-head $TrustedHead
```

`restore` проверяет цепочку и отпечаток, применяет подтверждённые удаления,
перевыбирает текущую цитату при необходимости и проверяет отсутствие удалённых
UUID перед commit. При потере исходной БД с неоднозначным `INTENT`, пропаже
доверенного отпечатка или утрате журнала восстановленный цитатник остаётся
закрытым. `init-new` предназначен только для новой базы. Политику хранения,
проверку происхождения исходной БД и порядок открытия сервиса после полного
восстановления ещё нужно утвердить по DEC-06.

### Проверки QUOTES

Запускайте тесты через Python из venv.

```powershell
python -m pytest -v backend/integration/test_quotes.py backend/integration/test_quotes_recovery.py
```

## Нагрузочное испытание и доказательства

[REPORT.md](REPORT.md) содержит проверку десяти критериев курса. [Инструкция запуска](infra/load/README.md) описывает 12-минутный сценарий на отдельном Compose-стенде, а [отчёт об испытании](docs/09_LOAD_TEST_REPORT.md) содержит результаты и ограничения измерений.

### Покрытие backend

Из корня репозитория в Bash с Python 3.12 и запущенным Docker. Для каждого запуска команда создаёт новый каталог результатов.

```bash
python -m pip install -r backend/requirements.lock coverage==7.12.0
out=$(mktemp -d)
mkdir -p "$out"/{unit,integration,combined}
export COVERAGE_RCFILE=backend/coverage.ini
COVERAGE_FILE="$out/unit/.coverage" python -m coverage run -m pytest
DORMEOW_INTEGRATION_COVERAGE="$out/containers" python -m pytest -v backend/integration
COVERAGE_FILE="$out/unit/.coverage" python -m coverage combine "$out/unit"
COVERAGE_FILE="$out/unit/.coverage" python -m coverage report --precision=2
COVERAGE_FILE="$out/integration/.coverage" python -m coverage combine "$out"/containers/*
COVERAGE_FILE="$out/integration/.coverage" python -m coverage report --precision=2
COVERAGE_FILE="$out/combined/.coverage" python -m coverage combine "$out/unit/.coverage" "$out/integration/.coverage"
COVERAGE_FILE="$out/combined/.coverage" python -m coverage report --precision=2 --fail-under=80
```

Unit-покрытие и покрытие из контейнеров выводятся отдельно. Порог CI применяется к объединению исполненных строк всех файлов `backend/app`. Для интеграционных тестов Compose использует отдельную цель сборки с Coverage.py. Отдельный том на тестовый проект сохраняет данные между перезапусками backend. При штатной остановке Uvicorn Coverage.py сохраняет последние данные, которые pytest копирует до удаления контейнера. CI публикует три JSON-отчёта в артефакте `backend-coverage`.
