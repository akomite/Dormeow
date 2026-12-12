# Dormeow — Data Model
Версия 1.0 · 10.12.2026

Основания: 01_SRS.md v1.0, 02_ARCHITECTURE.md v1.0 и 12 решений владельца по модели данных. Все решения владельца приняты. Дополнительные технические механизмы ниже являются проектными предложениями, а не результатами реализации.

## 1. Общие соглашения
Один PostgreSQL, три самостоятельные БД: dormeow_auth, dormeow_finance, dormeow_quotes. Девять основных таблиц. UUID v4 для идентичности сущностей; порядковые номера BIGINT не являются идентификаторами. snake_case, множественное число таблиц. TIMESTAMPTZ хранит абсолютный момент; бизнес-границы и отображение Europe/Moscow. Денежные суммы — целые рубли BIGINT, без float. Все поля NOT NULL, кроме явно обозначенных NULL. PK — первичный ключ, FK — внешний ключ, UQ — уникальность. UUID генерирует сервер; даты устанавливает сервер. Миграции Alembic отдельно для каждой БД. Межбазовых FK нет: ссылки проверяются через AUTH UserDirectory. Каждая БД имеет отдельную роль приложения. ACTIVE аккаунты не удаляются в MVP.

## 2. AUTH — ERD
```mermaid
erDiagram
 USERS ||--o| PROFILES : has
 USERS ||--o{ SESSIONS : owns
 USERS {
 uuid id PK
 varchar login UK
 text password_hash
 varchar status
 varchar role
 timestamptz created_at
 timestamptz approved_at
 }
 PROFILES {
 uuid user_id PK,FK
 varchar display_name
 varchar phone
 varchar bank_name
 varchar avatar_key
 varchar building
 varchar apartment
 timestamptz created_at
 timestamptz updated_at
 }
 SESSIONS {
 uuid id PK
 uuid user_id FK
 text token_hash UK
 timestamptz created_at
 timestamptz expires_at
 timestamptz revoked_at
 }
```
### users — FR-10–12
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| id | UUID | PK |
| login | VARCHAR(127) | UQ, ASCII [a-z0-9_-], длина 1–127; нижний регистр, неизменяем |
| password_hash | TEXT | Argon2id, не пустой |
| status | VARCHAR(16) | CHECK PENDING/ACTIVE, default PENDING |
| role | VARCHAR(16) | CHECK USER/ADMIN, default USER; назначается только оператором |
| created_at | TIMESTAMPTZ | default now() |
| approved_at | TIMESTAMPTZ | NULL для PENDING, обязательно для ACTIVE, не раньше created_at |

### profiles — FR-13–14
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| user_id | UUID | PK, FK users.id ON DELETE CASCADE |
| display_name | VARCHAR(50) | 1–50, не только пробелы |
| phone | VARCHAR(12) | +7 и 10 ASCII цифр; не уникален |
| bank_name | VARCHAR(100) | 1–100, не только пробелы |
| avatar_key | VARCHAR(64) | ключ из серверного списка готовых аватаров, default cat_01 (предложение) |
| building | VARCHAR(20) | NULL, строка, ведущие нули сохраняются |
| apartment | VARCHAR(20) | NULL, независимо от building |
| created_at | TIMESTAMPTZ | default now() |
| updated_at | TIMESTAMPTZ | при создании равно created_at, далее не раньше него |

Профиль создаётся только целиком для ACTIVE; наличие строки означает завершённость. Пустые необязательные строки нормализуются в NULL (предложение). Имя не уникально. Запись только владельцем. Допуск к основным функциям после заполнения профиля — ранее предложенное правило SRS.

### sessions — FR-12
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| id | UUID | PK |
| user_id | UUID | FK users.id ON DELETE CASCADE |
| token_hash | TEXT | UQ, хеш случайного непрозрачного токена; исходный токен не хранится |
| created_at | TIMESTAMPTZ | момент выдачи |
| expires_at | TIMESTAMPTZ | created_at + 30 суток, без продления |
| revoked_at | TIMESTAMPTZ | NULL либо момент отзыва, не раньше создания |

Действует при revoked_at IS NULL и now < expires_at. Несколько сессий разрешены. Logout отзывает текущую; сброс пароля отзывает все; самостоятельная смена — отзыв всех согласно предложению SRS. Удаление фоновой задачей через 30 суток после min(expires_at, revoked_at), если revoked_at задан, иначе expires_at. Отклонение PENDING удаляет аккаунт и сессии сразу. Смена хеша и отзыв атомарны. Индексы: users(login) UQ, users(status), sessions(token_hash) UQ, sessions(user_id), sessions(expires_at), sessions(revoked_at). PK/UQ не дублировать.

## 3. FINANCE — ERD
```mermaid
erDiagram
 FINANCIAL_PAIRS ||--o{ FINANCIAL_OPERATIONS : contains
 FINANCIAL_OPERATIONS ||--o{ SETTLEMENT_ITEMS : settlement
 FINANCIAL_OPERATIONS ||--o{ SETTLEMENT_ITEMS : debt
 FINANCIAL_OPERATIONS ||--o{ IDEMPOTENCY_KEYS : result
 FINANCIAL_PAIRS {
 uuid id PK
 uuid user_a_id
 uuid user_b_id
 bigint version
 timestamptz created_at
 }
 FINANCIAL_OPERATIONS {
 uuid id PK
 uuid pair_id FK
 bigint sequence_no
 varchar operation_type
 uuid creator_id
 bigint signed_amount
 varchar reason
 timestamptz created_at
 timestamptz cancelled_at
 uuid cancelled_by
 }
 SETTLEMENT_ITEMS {
 uuid settlement_id PK,FK
 uuid debt_id PK,FK
 }
 IDEMPOTENCY_KEYS {
 uuid id PK
 uuid initiator_id
 varchar command_type
 uuid request_key
 text request_hash
 uuid operation_id FK
 bigint result_version
 timestamptz created_at
 }
```
### financial_pairs — FR-03
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| id | UUID | PK |
| user_a_id | UUID | логическая ссылка AUTH |
| user_b_id | UUID | логическая ссылка AUTH |
| version | BIGINT | default 0, >=0, увеличивается на 1 при каждой успешной мутации |
| created_at | TIMESTAMPTZ | время создания |

CHECK user_a_id < user_b_id; UQ(user_a_id,user_b_id). Пара создаётся атомарно с первой задолженностью; конкурентное создание через unique/upsert. Пара сохраняется после отмен всех записей. Индекс user_b_id; UQ покрывает поиск по user_a_id.

### financial_operations — FR-01–05
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| id | UUID | PK |
| pair_id | UUID | FK financial_pairs.id ON DELETE RESTRICT |
| sequence_no | BIGINT | >0; UQ(pair_id,sequence_no); порядок создания |
| operation_type | VARCHAR(16) | CHECK DEBT/SETTLEMENT |
| creator_id | UUID | логическая ссылка AUTH, участник пары |
| signed_amount | BIGINT | !=0; DEBT от -100000 до 100000; SETTLEMENT не ограничено лимитом долга |
| reason | VARCHAR(255) | NULL; только DEBT |
| created_at | TIMESTAMPTZ | серверное время |
| cancelled_at | TIMESTAMPTZ | NULL либо время отмены >= created_at |
| cancelled_by | UUID | NULL либо участник пары; одновременно NULL/не NULL с cancelled_at |

Положительная сумма: B должен A; отрицательная: A должен B. Для погашения signed_amount = -баланс перед операцией. Сумма и создатель неизменяемы; отмена необратима, физического удаления нет. sequence_no присваивается под блокировкой пары, например из новой версии (пропуски после отмен допустимы). Баланс A = SUM(signed_amount) всех неотменённых операций, включая погашенные долги и действующие погашения; B = -A. Пустая сумма = 0. SUM в PostgreSQL возвращает numeric для BIGINT; проверять диапазон перед записью погашения, не допускать переполнения. Индексы: UQ(pair_id,sequence_no), частичный (pair_id,sequence_no DESC) WHERE operation_type='SETTLEMENT' AND cancelled_at IS NULL; при необходимости индекс действующих операций пары.

### settlement_items — FR-04–05
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| settlement_id | UUID | FK financial_operations.id ON DELETE RESTRICT |
| debt_id | UUID | FK financial_operations.id ON DELETE RESTRICT |

PK(settlement_id,debt_id), CHECK settlement_id != debt_id. Индекс debt_id. Прикладная проверка в транзакции: первая запись SETTLEMENT, вторая DEBT, одна пара, долг создан раньше погашения, долг не отменён на момент связывания. Не более одного действующего погашения на долг; исторических отменённых связей может быть несколько. Связи никогда не удаляются при отмене. Статус долга: CANCELLED если отменён, иначе SETTLED если связан с неотменённым погашением, иначе ACTIVE. Статус не хранится. Отмена долга только создателем и только ACTIVE; отмена погашения любым участником только последнего действующего по sequence_no. Нулевой баланс не создаёт погашение.

### idempotency_keys — FR-01–05
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| id | UUID | PK |
| initiator_id | UUID | логическая ссылка AUTH |
| command_type | VARCHAR(32) | DEBT_CREATE / SETTLE / CANCEL |
| request_key | UUID | клиентский ключ повторной отправки |
| request_hash | TEXT | хеш канонического payload, включая целевой ресурс |
| operation_id | UUID | FK financial_operations.id ON DELETE RESTRICT; для отмены — отменяемая запись |
| result_version | BIGINT | версия пары при успешном выполнении, >0 (дополнительное предложение) |
| created_at | TIMESTAMPTZ | время фиксации результата |

UQ(initiator_id,command_type,request_key), индекс operation_id. Хранить весь срок истории. Повтор с тем же хешем возвращает подтверждение исходного результата без повторной мутации; другой хеш — конфликт. Точный формат ответа определяется API. Проверять права даже при повторе. Ключ и операция фиксируются одним commit; ошибки не резервируют ключ. Конкурентный конфликт уникальности откатывает транзакцию, затем проверяется уже сохранённый результат.

### Транзакции FINANCE
1. Проверить сессию и участников через AUTH; поставить команду в очередь канонической пары. Окно 20 мс; сортировка ожидающих по имени, логину, серверному номеру. 2. Повторно проверить допуск, открыть транзакцию, заблокировать строку пары FOR UPDATE (создать при первой записи). 3. Проверить идемпотентность, актуальность версии и суммы для погашения, права и состояние. 4. Записать операцию/отмену, связи, ключ, увеличить version. 5. Commit; только затем WS-уведомление. При ошибке rollback. Для чтения истории и версии использовать один согласованный снимок (предложение: REPEATABLE READ либо один SQL). Разные пары независимы. Межбазовая атомарность не обещается.

## 4. QUOTES — ERD
```mermaid
erDiagram
 QUOTES o|--o| DAILY_QUOTE_STATE : selected
 QUOTES {
 uuid id PK
 uuid author_id
 uuid creator_id
 varchar text
 bigint sequence_no UK
 timestamptz created_at
 timestamptz updated_at
 }
 DAILY_QUOTE_STATE {
 uuid id PK
 uuid quote_id FK
 timestamptz selected_at
 timestamptz last_scheduled_at
 varchar selection_reason
 }
```
### quotes — FR-06–09
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| id | UUID | PK |
| author_id | UUID | логическая ссылка AUTH, неизменяем |
| creator_id | UUID | логическая ссылка AUTH, неизменяем |
| text | VARCHAR(1000) | 1–1000 символов, не только пробелы, plain text |
| sequence_no | BIGINT | UQ, >0, серверная последовательность |
| created_at | TIMESTAMPTZ | неизменяем |
| updated_at | TIMESTAMPTZ | NULL до редактирования, >= created_at |

Дубликаты разрешены. Редактирует только создатель, удаляет автор или создатель. Индексы (author_id,created_at DESC,sequence_no DESC), (created_at DESC,sequence_no DESC). Физическое удаление, без deleted_at. Сортировка по created_at, затем sequence_no. Пометка редактирования по updated_at.

### daily_quote_state — FR-08
| Поле | Тип | Ограничение / смысл |
|---|---|---|
| id | UUID | PK, CHECK фиксированный UUID 00000000-0000-4000-8000-000000000001 (предложение) |
| quote_id | UUID | NULL, FK quotes.id ON DELETE RESTRICT |
| selected_at | TIMESTAMPTZ | NULL при пустом выборе |
| last_scheduled_at | TIMESTAMPTZ | NULL до первого планового запуска, иначе граница 00/12 МСК |
| selection_reason | VARCHAR(32) | NEW_QUOTE / SCHEDULED_LATEST / SCHEDULED_RANDOM / DELETION / EMPTY |

Миграция создаёт одну строку; роль приложения не может её удалить или добавить другую. quote_id и selected_at одновременно NULL при EMPTY, иначе оба заданы. Все мутации цитат и плановый выбор блокируют эту строку до commit. Добавление сразу выбирает новую цитату; удаление текущей сначала заменяет ссылку, затем удаляет запись в той же транзакции. Редактирование сохраняет выбор. Плановая граница T: [T-12ч,T), последняя по времени/sequence_no, иначе случайная из допустимого архива без предыдущей при альтернативе. При удалении T — момент удаления, исключается удаляемая запись. При старте обработать последнюю пропущенную границу, не перезаписывать более поздний выбор (предложение SRS); last_scheduled_at монотонно обновляется даже если выбор не изменился. Повтор границы не меняет результат. Клиент обновляет при открытии и собственных действиях.

## 5. Межбазовые связи и ограничения
AUTH.users.id логически связан с financial_pairs.user_a_id/user_b_id, financial_operations.creator_id/cancelled_by, idempotency_keys.initiator_id, quotes.author_id/creator_id. Кардинальность: один пользователь — много ссылок; каждая обязательная ссылка — один существующий пользователь. Проверять ACTIVE и заполненность согласно SRS перед созданием. Не копировать контакты в другие БД. Отсутствующая ссылка после восстановления — ошибка целостности, не скрывать автоматически. CHECK не может надёжно проверять другие строки: межстрочные правила обеспечиваются сервисом под блокировкой и интеграционными тестами; прямые записи вне сервисов запрещены. FK, UNIQUE, CHECK и NOT NULL применяются в БД где возможны.

## 6. Backup и журнал удалений
Согласованный комплект трёх дампов ежедневно, семь последних комплектов; барьер записи охватывает HTTP, CLI, scheduler и фоновые задачи. Manifest содержит идентификатор комплекта, время, версии миграций и контрольные суммы. Восстановление только полного комплекта; проверка ссылок, отзыв всех сессий, восстановление расписания до открытия доступа. Потеря изменений после копии возможна.

Согласовано: отдельный защищённый журнал UUID удалённых цитат, вне восстанавливаемых БД, без текста и профилей. Предлагаемый протокол: durable append-only журнал с quote_id UUID, event_id UUID, phase INTENT/COMMITTED/ABORTED и timestamp TIMESTAMPTZ (формат файла определяется DevOps). Под блокировкой состояния записать и fsync INTENT до удаления; commit БД, затем fsync COMMITTED до подтверждения клиенту. При известном rollback записать ABORTED. При сбое между фазами не открывать сервис до сверки незавершённых намерений с текущей БД; если исходная БД потеряна, неоднозначные INTENT требуют решения оператора (консервативное исключение цитаты либо отказ восстановления). Нельзя гарантировать атомарность файла и PostgreSQL без дополнительного протокола. При восстановлении применить подтверждённые удаления, пересчитать выбор при необходимости, проверить отсутствие ссылок на удалённые цитаты. Журнал защищать от изменения и потери, хранить независимо от дампов; если журнал недоступен, не открывать восстановленный цитатник. Хранить UUID бессрочно в MVP (предложение). Старые дампы могут содержать текст до ротации. Проверить сценарии сбоя каждой фазы, повторное применение, потерю журнала. Технический протокол требует утверждения и испытаний.

## 7. Проверки и трассировка
AUTH: AC-10–14, уникальность логина при гонке, отклонение PENDING, независимые сессии, границы очистки, обязательные поля. FINANCE: AC-01–05, противоположные балансы, нулевой баланс, два погашения и отмена последнего, повторное погашение ранее восстановленного долга, отмена создателем, одинаковый ключ при гонке, версия изменилась при прежней сумме, rollback, чужая пара. QUOTES: AC-06–09, границы 12ч, одновременный scheduler/create/delete, физическое удаление, пустой архив, пропущенный запуск. Backup: согласованный снимок, восстановление трёх БД и журнал. Все проверки пока проектные, не выполнены.

## 8. Журнал решений и открытые детали
Все 12 решений владельца отражены: TIMESTAMPTZ, три AUTH таблицы, профиль целиком, лимиты полей, неуникальный телефон, единая таблица операций, вычисляемый статус, версия+сумма, бессрочная идемпотентность в рамках истории, singleton выбора, очистка сессий через 30 дней, внешний журнал удалений. Дополнительные предложения: UUID v4, default avatar, result_version, формат журнала и crash recovery, согласованный снимок чтения, конкретные индексы. Открыты точный API, политика пагинации, сериализация BIGINT для JS, механизм барьера и проверка протокола журнала. SRS и архитектура не изменены; ранее открытые вопросы в них уточняются настоящим документом.
