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
ожидающих команд. Предлагаемый вариант для DEC-08 фиксирует имя при постановке,
сравнивает его в Unicode NFC без учёта регистра, ставит «ё» сразу после «е»
и применяет кодовые точки к остальным символам. При равном имени сравниваются
логин и затем порядок постановки. Права перепроверяются под блокировкой пары.
AUTH и FINANCE используют отдельные транзакции. Интерфейс публикации
вызывается после commit новой мутации и подготовлен для подключения в PR-07.

Интеграционные тесты FINANCE запускаются в отдельном Compose-проекте командой
`python -m pytest -v backend/integration/test_finance.py` через Python из venv.
