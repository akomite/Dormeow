# Dormeow — Sequence & Activity Diagrams

Версия 1.0 · 10.12.2026 · проектная спецификация, не свидетельство реализации.

Основания: 01_SRS.md v1.0, 02_ARCHITECTURE.md v1.0, 03_DATA_MODEL.md v1.0, 04_API.yaml v1.0.0, 04_WEBSOCKET.md v1.0. Все пути REST ниже относительны `/api/v1`, кроме `/health`. CLI не является HTTP API. Диаграммы Mermaid; участники Service включают application orchestration, domain rules и собственный repository/UoW, если не выделены отдельно. Межмодульные вызовы только через публичные интерфейсы. Транзакции локальны одной БД.

## 0. Общие правила всех сценариев

Nginx → FastAPI router → проверка формата, Origin/CSRF для мутаций, rate limit, сессия и допуск согласно x-access OpenAPI → application service. Гость получает CSRF через GET /auth/csrf; после входа получает новый токен. Cookie HttpOnly, Secure при HTTPS; HTTP только localhost. Ошибки: 401 недействительная сессия, 403 CSRF_INVALID/ACCESS_DENIED/PROFILE_REQUIRED/ACCOUNT_PENDING, 404 отсутствующий или скрытый ресурс, 422 VALIDATION_ERROR, 429 RATE_LIMITED с Retry-After, 500 внутренняя ошибка, 503 недоступность. Точный код и статус согласно контракту конкретной операции. Единый error с request_id, без секретов; /health имеет отдельную схему. Клиент локализует code, сохраняет введённые несекретные данные при исправимой ошибке, не считает сетевой timeout доказательством rollback. Личные ответы no-store. Все изменяющие операции участвуют в межпроцессном барьере записи (предложение реализации); rollback при известной ошибке до commit, после commit не имитировать откат. Метрики и логи без личных данных. Время TIMESTAMPTZ, расписания Europe/Moscow. Большие числа в API — строки. Общие ошибки применяются к каждой диаграмме даже если не повторены.

## SD-01. Регистрация — FR-10, NFR-SEC
Предусловие: гость, CSRF. Постусловие: ровно один PENDING, без сессии.
```mermaid
sequenceDiagram
 actor U as Browser
 participant A as RegistrationService
 participant D as AUTH DB
 U->>A: GET /auth/csrf
 A-->>U: Token
 U->>A: POST /auth/register
 A->>A: Validate and normalize login; Argon2id off event loop
 A->>D: BEGIN; INSERT PENDING with unique login
 alt Unique login
  D-->>A: COMMIT
  A-->>U: 201 Account
 else Duplicate including concurrent insert
  D-->>A: ROLLBACK
  A-->>U: 409 LOGIN_TAKEN
 end
```
Логин ASCII 1–127, без учёта регистра; пароль 6–30 по BR-AUTH-02, подтверждение совпадает, без обрезки. Некорректный ввод 422 до записи; сбой БД rollback. Не возвращать пароль или хеш. При потере ответа пользователь может попробовать вход; повтор регистрации не создаёт дубликат.

## SD-02. Вход — FR-12
Предусловие: гость с CSRF. Постусловие: независимая сессия на 30 дней либо отказ.
```mermaid
sequenceDiagram
 actor U as Browser
 participant A as SessionService
 participant D as AUTH DB
 U->>A: POST /auth/login
 A->>D: Read normalized login and hash
 A->>A: Verify Argon2id off event loop
 alt Invalid credentials
  A-->>U: 401 INVALID_CREDENTIALS
 else Valid
  A->>D: BEGIN; recheck account and hash; insert token hash
  D-->>A: COMMIT
  A-->>U: 200 Me + session cookie
  U->>A: GET /auth/csrf
  A-->>U: New token
  U->>U: Route by status and profile
 end
```
Не раскрывать существование аккаунта; учитывать лимит неудачных входов. Повторная проверка хеша/аккаунта исключает создание сессии по устаревшему паролю. PENDING допускается к экрану ожидания. GET /auth/me восстанавливает состояние при перезагрузке; 401 очищает локальный кеш.

## SD-03. Модерация — FR-11
Предусловие: доверенный оператор CLI. Постусловие: ACTIVE или удалённая заявка.
```mermaid
sequenceDiagram
 actor O as Admin operator
 participant A as AdminService CLI
 participant D as AUTH DB
 O->>A: List pending accounts
 A->>D: SELECT PENDING
 D-->>O: Pending list via CLI
 O->>A: Approve or reject UUID
 A->>D: BEGIN; lock account
 alt PENDING and approve
  A->>D: Set ACTIVE and approved_at
  D-->>A: COMMIT
 else PENDING and reject
  A->>D: Delete account and sessions
  D-->>A: COMMIT
 else Missing or already processed
  D-->>A: ROLLBACK; no change
 end
 A-->>O: CLI result
```
Обычный пользователь не имеет доступа к CLI. Нет лимита 20 аккаунтов. Отклонённый логин освобождается; повторная регистрация получает новый UUID. При следующем /auth/me отклонённая сессия получает 401; одобренная — ACTIVE. Ошибка записи не меняет заявку.

## SD-04. Профиль и каталог — FR-13–14
Предусловие: ACTIVE для своего профиля; complete для каталога. Постусловие: сохранён полный профиль или прежнее состояние.
```mermaid
sequenceDiagram
 actor U as Browser
 participant A as ProfileService / UserDirectory
 participant D as AUTH DB
 participant Q as Quotes public interface
 U->>A: GET /avatars
 A-->>U: Preset catalog
 U->>A: PUT /profiles/me
 A->>A: Validate mandatory fields and normalize phone
 alt Valid owner and values
  A->>D: BEGIN; upsert full profile
  D-->>A: COMMIT
  A-->>U: 200 Profile
 else Invalid
  A-->>U: 422 or 403
 end
 U->>A: GET /users and GET /users/{user_id}
 A->>D: Read eligible profiles
 A-->>U: 200 directory/profile
 U->>Q: GET /quotes?author_id=UUID
 Q-->>U: 200 QuotePage
 U->>U: Copy phone locally
```
Имя 1–50, банк 1–100, телефон +7 и 10 цифр, не уникален; корпус/квартира независимы до 20, ведущие нули сохраняются. PUT очищает отсутствующие адресные поля; отсутствующий avatar_key сохраняет текущий при обновлении. Логин не меняется. Чужой профиль не редактируется. Пустой профиль не создаётся. Ошибка clipboard не меняет БД.

## SD-05. Выход, смена и сброс пароля — FR-12
```mermaid
sequenceDiagram
 actor U as Browser
 actor O as Admin CLI
 participant A as SessionService / AdminService
 participant D as AUTH DB
 alt Logout
  U->>A: POST /auth/logout
  A->>D: BEGIN; revoke current session; COMMIT
  A-->>U: 204; clear cookie
 else Change password
  U->>A: POST /auth/change-password
  A->>A: Verify old and validate new password
  alt Valid
   A->>D: BEGIN; recheck hash; replace hash; revoke all; COMMIT
   A-->>U: 204; clear cookie
  else Invalid old password or input
   A-->>U: Contract error; no change
  end
 else Admin reset after identity verification
  O->>A: Reset password via CLI
  A->>D: BEGIN; replace hash; revoke all; COMMIT
  A-->>O: CLI result
 end
```
После выхода очистить кеш и закрыть WS текущей вкладки; другие сессии сохраняются. После смены/сброса все старые сессии недействительны; WS закрывается при проверке. Истёкшие/отозванные сессии очищаются через 30 дней после окончания действия, отдельной транзакцией фоновой задачи. При неизвестном результате смены пароля проверить вход; не повторять автоматически.

## SD-06. Создание долга — FR-01–03
```mermaid
sequenceDiagram
 actor U as Browser A
 participant F as FinanceService
 participant A as AUTH public interface
 participant Q as PairQueue
 participant D as FINANCE DB
 participant W as WS gateway
 U->>F: POST /finance/debts + Idempotency-Key
 F->>A: Validate session and participants
 F->>Q: Enqueue canonical pair
 Q->>F: Dispatch after ordering
 F->>A: Recheck access
 F->>D: BEGIN; get/create pair; lock; check key
 alt New valid command
  F->>D: Insert debt, increment version, save receipt/key
  D-->>F: COMMIT
  F-->>U: 201 MutationReceipt
  F->>W: Notify pair/version after commit
 else Replay or conflict
  F->>D: End without mutation
  F-->>U: Original receipt or 409
 end
```
Долг 1–100000 целых рублей, причина необязательна до 255, направление I_OWE/OWED_TO_ME, участники различны. Создатель из сессии. Канонический порядок UUID; положительная сумма в БД означает долг в пользу A. Ошибка первой записи не оставляет пустую пару. При rollback нет WS. HTTP и WS после commit могут приходить в любом порядке.

## SD-07. Полное погашение — FR-04
```mermaid
sequenceDiagram
 actor U as Browser
 participant F as FinanceService / PairQueue
 participant D as FINANCE DB
 participant W as WS gateway
 U->>F: GET /finance/pairs/{pair_id}
 F-->>U: Balance and version
 U->>U: Confirm displayed amount and direction
 U->>F: POST settlements + key + expected_version/balance
 F->>F: Queue and recheck AUTH access
 F->>D: BEGIN; lock pair; check idempotency
 alt Successful replay
  F-->>U: Original 201 receipt; no event
 else New command
  F->>D: Calculate balance and active debts
  alt Version or signed balance differs
   F->>D: ROLLBACK
   F-->>U: 409 FINANCE_STATE_CHANGED with current state
  else Zero balance
   F->>D: ROLLBACK
   F-->>U: 409 ZERO_BALANCE
  else Match and nonzero
   F->>D: Insert opposite amount; link active debts; version and key
   D-->>F: COMMIT
   F-->>U: 201 receipt
   F->>W: Notify both participants
  end
 end
```
Отказ в диалоге не вызывает запрос. При конфликте повторное подтверждение с новым ключом и актуальным состоянием. Баланс в API относительно инициатора; внутри БД относительно A. Закрываются все активные долги, не только долги одного направления. Частичного погашения нет.

## SD-08. Отмена — FR-05
```mermaid
sequenceDiagram
 actor U as Browser
 participant F as FinanceService / PairQueue
 participant D as FINANCE DB
 participant W as WS gateway
 U->>U: Confirm cancellation
 U->>F: POST /finance/operations/{operation_id}/cancel + key
 F->>F: Resolve own pair; queue; recheck access
 F->>D: BEGIN; lock pair; check key and state
 alt Valid active own debt or latest active settlement
  F->>D: Set cancelled_at/by; retain links; increment version; save receipt
  D-->>F: COMMIT
  F-->>U: 200 receipt
  F->>W: Notify pair/version
 else Not cancellable
  F->>D: ROLLBACK
  F-->>U: 409 OPERATION_NOT_CANCELLABLE or access error
 end
```
Повтор успешного ключа возвращает квитанцию до проверки состояния. Долг отменяет только создатель, если не связан с действующим погашением. Погашение отменяет любой участник, только последнее действующее. Отмена необратима; связи сохраняются, но перестают закрывать долги. Отменённые записи скрыты; баланс пересчитывается. Чужая операция 404.

## SD-09. Конкуренция и идемпотентность — FR-01–05, NFR-DATA
```mermaid
sequenceDiagram
 actor M as Masha
 actor A as Anna
 participant Q as PairQueue
 participant F as FinanceService
 participant D as FINANCE DB
 M->>Q: Command at t=0
 A->>Q: Command at t=8ms
 Note over Q: 20ms initial collection window
 Q->>Q: Sort waiting by name, login, server order
 Q->>F: Anna first
 F->>D: Lock pair; key; mutation; COMMIT
 F-->>A: Receipt
 Q->>F: Masha next
 F->>D: Lock pair; key; recheck state
 D-->>F: COMMIT or rollback
 F-->>M: Receipt or conflict
 M->>Q: Retry same key after lost response
 Q->>F: Dispatch
 F->>D: Read successful key under transaction
 F-->>M: Same receipt; no new event
```
При занятой очереди сортируются ожидающие на момент следующего отбора; начатая команда не прерывается. Разные пары независимы. Русская локаль без регистра, затем логин и серверный номер. Ключ scoped по инициатору и типу команды; хеш включает ресурс и нормализованный payload. Другой payload 409 IDEMPOTENCY_CONFLICT. Уникальность ключа защищает и от гонки между разными парами; проигравшая транзакция откатывается, затем проверяется сохранённый ключ. Ошибки не резервируют ключ. Очередь в памяти теряется при падении, повтор с тем же ключом безопасен. Снимок чтения пары и операций согласован; cursor привязан к версии, 409 CURSOR_STALE требует начать заново.

## SD-10. WebSocket и синхронизация — FR-03, NFR-SEC/PERF
```mermaid
sequenceDiagram
 actor U as Browser tab
 participant W as WS gateway
 participant A as AUTH
 participant F as Finance REST
 U->>W: Upgrade /ws/v1/finance with cookie and Origin
 W->>A: Check session and complete profile
 alt Allowed
  W-->>U: 101 Switching Protocols
  U->>F: GET pairs and open histories
  F-->>U: Snapshots
  loop After committed mutation
   W->>A: Recheck session and pair membership
   W-->>U: finance.updated pair_id/version
   U->>F: Invalidate and refetch
   F-->>U: Snapshot
  end
 else Denied
  W-->>U: HTTP 401/403 before upgrade
 end
 opt Disconnect
  U->>U: Backoff and check auth
  U->>W: Reconnect
  U->>F: Full resync
 end
```
Одно соединение на вкладку, все свои пары, без клиентских бизнес-команд. События best effort, не гарантируют replay. Версии сравнивать BigInt; устаревший снимок не принимать. При 4401/4403 прекратить reconnect до восстановления допуска. При переполнении очереди 1013; медленный клиент не блокирует commit. Периодические проверки сессии 5s, сверка REST 30s, backoff 1–30s с jitter — предложения WS-контракта. При фокусе вкладки сверка. Цель p95 доставки ≤1s; потерянные события учитываются отдельно.

## SD-11. Добавление цитаты — FR-06, FR-08
```mermaid
sequenceDiagram
 actor U as Browser
 participant Q as QuoteService
 participant A as AUTH public interface
 participant D as QUOTES DB
 U->>Q: POST /quotes
 Q->>A: Check creator and eligible author
 Q->>D: BEGIN; lock daily_quote_state
 Q->>D: INSERT quote and set daily state NEW_QUOTE
 alt Success
  D-->>Q: COMMIT
  Q-->>U: 201 Quote
  U->>U: Invalidate archive, author and daily cache
 else DB error
  D-->>Q: ROLLBACK
  Q-->>U: Contract error
 end
```
Текст 1–1000, не только пробелы, plain text. Автор и создатель могут совпадать; одинаковые цитаты допустимы. Создатель из сессии. При неизвестном результате POST сначала перечитать архив; финансовая идемпотентность здесь не обещана.

## SD-12. Плановый выбор — FR-08
```mermaid
sequenceDiagram
 participant S as APScheduler
 participant Q as DailyQuoteSelector
 participant D as QUOTES DB
 S->>Q: Scheduled boundary T at 00/12 MSK
 Q->>D: BEGIN; lock daily state
 alt Boundary already processed
  Q->>D: End without change
 else New boundary
  Q->>D: Read eligible archive before T
  Q->>Q: Select latest in 12h or random fallback
  Q->>D: Persist choice and last_scheduled_at
  D-->>Q: COMMIT
 end
```
При пустом архиве quote_id/selected_at NULL. При сбое rollback, граница не отмечается выполненной. Чтение GET /quotes/daily не меняет выбор; клиенты видят обновление при открытии или собственных действиях. Правило исключения предыдущей только при случайном выборе — предложение SRS, не новое согласование.

## SD-13. Редактирование цитаты — FR-09
```mermaid
sequenceDiagram
 actor U as Browser
 participant Q as QuoteService
 participant D as QUOTES DB
 U->>Q: PATCH /quotes/{quote_id} text
 Q->>D: BEGIN; lock daily state; read quote
 alt Creator and valid text
  Q->>D: Update text and updated_at only
  D-->>Q: COMMIT
  Q-->>U: 200 Quote
  U->>U: Refresh archive, author and daily
 else Missing or forbidden or invalid
  Q->>D: ROLLBACK
  Q-->>U: 404/403/422
 end
```
Автор без права создателя не редактирует. ID, автор, создатель, created_at и выбор цитаты дня сохраняются. Пометка «Изменено» по updated_at; текст текущей цитаты обновляется сразу в ответах сервера.

## SD-14. Удаление и журнал — FR-09, NFR-DATA
```mermaid
sequenceDiagram
 actor U as Browser
 participant Q as QuoteService
 participant D as QUOTES DB
 participant J as External deletion journal
 U->>U: Confirm delete
 U->>Q: DELETE /quotes/{quote_id}
 Q->>D: BEGIN; lock daily state; check author/creator
 alt Allowed and exists
  Q->>J: Append INTENT and fsync
  Q->>D: Replace daily if needed; DELETE quote
  alt Commit confirmed
   D-->>Q: COMMIT
   Q->>J: Append COMMITTED and fsync
   Q-->>U: 204 only after durable confirmation
  else Known rollback
   D-->>Q: ROLLBACK
   Q->>J: Append ABORTED and fsync
   Q-->>U: Contract error
  end
 else Forbidden or missing
  Q->>D: ROLLBACK
  Q-->>U: 403/404
 end
```
Если INTENT не сохранён, не удалять. При неопределённом commit или сбое финальной записи не утверждать успех/rollback; закрыть доступ к затронутому цитатнику до сверки (предлагаемый fail-closed протокол). При текущей цитате выбрать замену относительно момента удаления, исключив удаляемую, затем удалить в одной транзакции. Журнал только UUID и технические поля, без текста. Отказ от подтверждения не вызывает запрос. Протокол не является распределённой атомарной транзакцией.

## SD-15. Пропущенное обновление — FR-08, NFR-AVL
```mermaid
sequenceDiagram
 participant B as Backend startup
 participant Q as DailyQuoteSelector
 participant D as QUOTES DB
 B->>Q: Compute latest Moscow boundary T
 Q->>D: BEGIN; lock state; read last_scheduled_at
 alt T not processed
  alt Selection already newer than T
   Q->>D: Advance boundary only
  else No newer selection
   Q->>D: Select from eligible quotes created before T
   Q->>D: Persist choice and boundary
  end
  D-->>Q: COMMIT
 else Already processed
  Q->>D: End without change
 end
 Q-->>B: Ready or error
```
Выполняется только последняя пропущенная граница, не все подряд. Повтор идемпотентен. Если ошибка — readiness не подтверждать до успешной сверки. Не перезаписывать более поздний выбор — предложение SRS/Data Model.

## SD-16. Запуск и миграции — NFR-AVL/MNT, DEV-04
```mermaid
sequenceDiagram
 actor O as Operator
 participant C as Docker Compose
 participant D as PostgreSQL
 participant M as Alembic
 participant B as Backend
 participant N as Nginx
 O->>C: docker compose up -d
 C->>D: Start and initialize three DBs if new
 C->>M: Apply migrations per DB
 alt All migrations successful
  M-->>C: Success
  C->>B: Start one worker
  B->>B: Reconcile journal and missed schedule
  B->>D: Check all three DBs
  B-->>C: /health 200 when ready
  C->>N: Serve SPA and proxy API/WS
 else Migration or readiness failure
  M-->>C: Failure
  C-->>O: Not ready; inspect safe logs
 end
```
Предложение: отдельный одноразовый migration job, не три конкурентных мигратора; миграции каждой БД независимы, при частичном успехе не открывать приложение, исправить и повторить безопасно. Не удалять volumes при обычном перезапуске. /health 503 при неготовности, без внутренних деталей. Prometheus/Grafana стартуют по Compose; /metrics только внутренняя сеть. Swagger только Dev/Test.

## SD-17. Резервное копирование — NFR-DATA/AVL
```mermaid
sequenceDiagram
 participant S as Backup scheduler
 participant G as Global write barrier
 participant D as PostgreSQL three DBs
 participant V as Protected backup storage
 S->>G: Acquire exclusive barrier and drain writers
 alt Barrier acquired
  S->>D: pg_dump AUTH, FINANCE, QUOTES
  D-->>S: Three dumps
  S->>V: Stage dumps and verify checksums
  alt Complete verified set
   S->>V: Publish manifest atomically
   S->>V: Retain seven latest successful sets
  else Failure
   S->>V: Discard incomplete staging; retain old sets
  end
  S->>G: Release barrier in cleanup
 else Timeout or failure
  S->>S: Record failed backup; no successful manifest
 end
```
Ежедневно; пропущенный запуск после старта — предложение SRS. Барьер охватывает HTTP, CLI, scheduler и фоновые записи, включая журнал удаления. Предложение: межпроцессный shared/exclusive advisory lock на выделенных соединениях AUTH; все writers обязаны соблюдать единый порядок блокировок, обычный asyncio.Lock недостаточен. Дампы вне DB volume, защищены; журнал отдельно. Не удалять старые успешные комплекты до публикации нового. Метрика успеха/ошибки, измерить длительность паузы; конкретный timeout не согласован.

## SD-18. Аварийное восстановление — NFR-DATA/AVL
```mermaid
sequenceDiagram
 actor O as Operator
 participant B as Maintenance mode
 participant V as Backup storage
 participant D as PostgreSQL
 participant J as External journal
 O->>B: Stop writers and public access
 B->>V: Verify complete manifest and checksums
 B->>J: Verify journal availability and integrity
 alt Valid set and journal
  B->>D: Restore all three DBs in isolated environment
  B->>J: Resolve pending intents and read committed UUIDs
  B->>D: Apply deletions and repair daily selection
  B->>D: Validate references, versions, balances; revoke sessions
  B->>B: Apply compatible migrations and reconcile schedule
  alt Checks pass
   B-->>O: Ready for explicit reopening
  else Checks fail
   B-->>O: Remain closed; investigate
  end
 else Missing or corrupt set/journal
  B-->>O: Abort restore; remain closed
 end
```
Не восстанавливать одну БД отдельно. Неоднозначный INTENT при потере исходной БД требует решения оператора: консервативное исключение цитаты или отказ восстановления. Не открывать восстановленный цитатник при отсутствии журнала. Потеря изменений после копии возможна; старые дампы могут содержать текст до ротации. Проверить отсутствие удалённых цитат и межбазовых сирот, согласованность финансовых связей и версий. Сессии отозвать, кеши клиентов очистить через повторный вход. Тест восстановления до защиты обязателен.

## AD-01. Навигация после входа
```mermaid
flowchart TD
 A[GET auth/me or login] --> B{Valid session?}
 B -->|No| C[Login]
 B -->|Yes| D{PENDING?}
 D -->|Yes| E[Waiting screen]
 D -->|No| F{Profile exists?}
 F -->|No| G[Complete profile]
 F -->|Yes| H[Home]
 G -->|Successful PUT| H
```

## AD-02. Финансовая отмена
```mermaid
flowchart TD
 A[Confirmed cancellation] --> B{Own pair and valid session?}
 B -->|No| X[Reject]
 B -->|Yes| C{Successful key replay?}
 C -->|Yes| R[Return receipt]
 C -->|No| D{Not cancelled?}
 D -->|No| X
 D -->|Yes| E{Debt?}
 E -->|Yes| F{Creator and no active settlement?}
 E -->|No| G{Latest active settlement?}
 F -->|No| X
 G -->|No| X
 F -->|Yes| H[Cancel in transaction]
 G -->|Yes| H
 H --> I[Increment version and save key]
 I --> J[Commit then notify]
```
Другой payload для существующего ключа отклоняется до проверки состояния. Все проверки состояния под блокировкой пары.

## AD-03. Выбор цитаты дня
```mermaid
flowchart TD
 A[Trigger] --> B{New quote?}
 B -->|Yes| C[Select new quote]
 B -->|No| D[Eligible archive excluding deleted quote]
 D --> E{Empty?}
 E -->|Yes| F[Clear selection]
 E -->|No| G{Fresh quote in 12h?}
 G -->|Yes| H[Latest by time and sequence]
 G -->|No| I[Random excluding previous if alternatives]
 C --> J[Persist atomically]
 F --> J
 H --> J
 I --> J
```
Для плановой границы T интервал [T−12h,T); при удалении T — момент удаления. Проверки пропущенной/повторной границы выполняются до выбора. Редактирование не запускает выбор.

## AD-04. Сверка журнала удалений (предложение)
```mermaid
flowchart TD
 A[Service closed for reconciliation] --> B{Journal readable?}
 B -->|No| X[Remain closed]
 B -->|Yes| C{Unresolved INTENT?}
 C -->|No| H[Apply committed deletions on restore]
 C -->|Yes| D{Original DB available?}
 D -->|Yes| E{Quote exists?}
 E -->|Yes| F[Record ABORTED]
 E -->|No| G[Record COMMITTED]
 D -->|No| I[Operator resolves or aborts]
 F --> C
 G --> C
 I -->|Resolved| C
 I -->|Abort| X
 H --> J[Repair daily state and validate]
 J -->|Pass| K[Allow reopening]
 J -->|Fail| X
```

## Трассировка и открытые вопросы
SD-01–05: AC-10–14; SD-06–10: AC-01–05; SD-11–15: AC-06–09; SD-16–18: NFR-AVL, DATA, MNT и DEV-04/06. Все диаграммы проектные. Проверить гонки регистрации/смены пароля, повтор ключа между парами, сбой после commit до WS, отмену двух последовательных погашений, границы 12 часов, все фазы журнала, сбой частичной миграции и восстановления. Не согласованы отдельно: точная реализация барьера, timeout, migration job, протокол crash recovery журнала, параметры WS и приоритет свежей цитаты над исключением предыдущей (унаследованные предложения). В SD-09 добавлена обработка гонки ключа между парами; в SD-02/05 повторная проверка хеша — технические предложения для целостности. При расхождении с утверждёнными требованиями не менять поведение молча: согласовать ADR/контракт. Mermaid синтаксис требует проверки рендерером; тесты приложения ещё не выполнялись.
