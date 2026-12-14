# SG-BE-002.3 — YDB User Storage
## Проект архитектурного решения — на согласование, не реализация

Основание: новое решение владельца от 11.12.2026 — пользовательские и
персональные данные только в YDB; общие продуктовые данные в Supabase
PostgreSQL. Предыдущий baseline: PR #5, SHA `080cca2c1450cb41fc18911ee0925e664e97aa31`,
80/80 backend tests. PR #5 не слит; main содержит Foundation, но не
0002_registration_identity. PR #6 использует временную базу frontend/review-base-registration
на указанном SHA; PR #7 остаётся отдельной инфраструктурной веткой.
Предлагается согласовать этот документ в существующем PR #5, чтобы не
выпускать промежуточную PostgreSQL-реализацию регистрации в main.
Прежний ARCHITECTURE.md и действующий REGISTRATION_IDENTITY_CONTRACT.md
описывают старое хранение до утверждения этого проекта. После согласования
обновить их и README/BACKEND_FOUNDATION согласованно, не оставляя двух
действующих архитектур. Код, миграции, OpenAPI и инфраструктура в данном
checkpoint не изменяются.

## 1. Границы хранения

| YDB — единственный источник пользовательских данных | PostgreSQL — общая продуктовая БД |
| --- | --- |
| Внутренний UUID, профиль, Telegram ID | Foundation, будущие вузы и академические группы |
| Прогресс регистрации, синтетические согласия | Будущие общие расписания и групповые материалы |
| Digest авторизационных секретов, session context, replay ledger | Общие продуктовые данные без персональных копий |

В рамках задачи PostgreSQL не получает ни UUID регистрации, ни Telegram ID,
ни имена, ни контекст сессии, ни digest. Никаких dual-write, fallback,
синхронизации, копирования, чтения legacy, данных пользователей в Supabase
Auth/Data API или сквозной транзакции между БД. Будущая связь членства и
общих данных по UUID, разграничение группового контента и персональных
данных требуют отдельного решения; не реализуются сейчас. YDB сама по себе
не является основанием для правомерной обработки персональных данных.

## 2. Предлагаемая физическая схема v0001

Row-oriented YDB tables в отдельном пространстве StudGroup 2.0. Все ключи
NOT NULL; UUID представлены канонической lowercase Utf8 строкой (36 знаков),
Telegram ID Uint64, digests String (binary, строго 32 bytes), даты Timestamp
UTC с сохранением микросекунд; adapter преобразует значения SDK в строгие
Python типы. Обязательные поля NOT NULL там, где это поддерживает выбранная
версия YDB; при отсутствии поддержки для non-key колонок обязательность
проверяется на каждой записи и чтении. Только display_name и revoked_at
допустимо отсутствуют в предметной модели. Не полагаться на PostgreSQL
FK, CHECK, SELECT FOR UPDATE или advisory locks. Схема ниже проектная,
не исполняемый DDL.

| Таблица | Первичный ключ | Другие поля |
| --- | --- | --- |
| users | id Utf8 (UUID) | telegram_user_id Uint64 (обратная связь), display_name Utf8 nullable, created_at, updated_at |
| telegram_accounts | telegram_user_id Uint64 | user_id Utf8, created_at |
| registration_sessions | user_id Utf8 | next_step Utf8, test_consent_version Utf8, test_consent_at, created_at, updated_at |
| auth_sessions | id Utf8 (UUID session context) | user_id Utf8, token_digest String, proof_digest String, proof_valid_until, scope Utf8, created_at, expires_at, revoked_at nullable |
| auth_token_keys | token_digest String | session_id Utf8 |
| consumed_proofs | proof_digest String | session_id Utf8, proof_valid_until |

Четыре основные сущности сохранены. Две служебные таблицы — строго
транзакционные ключевые lookup/uniqueness guards, а не второй источник
пользовательских данных. Содержимое ключей и их связей неизменно до
отдельно утверждённой политики очистки. В YDB дополнительно хранится
неперсональная таблица schema_migrations: version Uint32 PK, checksum Utf8,
applied_at Timestamp. Нет необходимости в индексах по имени или Telegram
username. Синхронный вторичный индекс user_id для auth_sessions может
появиться только при отдельной необходимости, не требуется текущими API.

Зачем guard tables вместо уникальных secondary indexes: первичные ключи,
проверяемый INSERT и serializable point reads дают необходимую уникальность
независимо от наличия конкретной реализации уникального индекса в целевой
версии. Документация YDB описывает GLOBAL UNIQUE SYNC как альтернативу,
но в этой модели не использовать две конкурирующие реализации. Не использовать
ASYNC индексы для принятия решений об авторизации. Уникальность Telegram ID
обеспечивается PK telegram_accounts; обратное соответствие одному UUID —
PK users, строгое создание нового users через INSERT и сохранение обратной
связи в одной транзакции; связывать существующего пользователя с другим
Telegram ID запрещено. При чтении проверять взаимное соответствие users и
telegram_accounts, принадлежность registration_sessions, соответствие
session_id и digest между guard rows и auth_sessions. Никакого автоматического
ремонта противоречивых данных; ошибка 500/503 с безопасной категорией,
без авторизации. Сами YDB PK не заменяют внешние ключи: целостность ссылок
гарантируется единственным писателем через этот адаптер и проверками.
Новая привязка аккаунтов, каскадные удаления и доступ других писателей
не входят в задачу.

## 3. Транзакционная модель

Официальный Python SDK `ydb`, native Query API, bounded QuerySessionPool;
`QuerySerializableReadWrite` для всех операций регистрации, включая чтение
состояния (одна согласованная транзакция, не stale/online inconsistent read).
Использовать типизированные параметризованные YQL, точечные чтения по PK,
INSERT для новых идентификаторов и guards, UPDATE только существующих
записей. Не UPSERT ключей, которые должны быть одноразовыми. Каждый запрос
в транзакции полностью считывается; commit/rollback явны. Все изменения
identity/profile/session/replay в одной YDB транзакции.

### Авторизация

1. Существующие gate/origin/DTO/consent/HMAC-проверки; не изменять публичный
   API. Вне транзакции не создавать persistent state.
2. Начать serializable transaction; прочитать входящую cookie по SHA-256
   через auth_token_keys и auth_sessions, проверить соответствие session ID,
   context и связей. Перед выдачей любых данных повторно проверять время.
3. Точечно прочитать consumed_proofs по digest проверенной подписи.
   Если существует: только совпадающая активная cookie + корректный
   предъявленный контекст (если был передан на auth) + проверенный свежий
   proof дают 200 без нового токена; иначе 409 telegram_init_data_replayed.
   Любая порча guard/session связей — отказ, не повторная выдача сессии.
4. Прочитать telegram_accounts по проверенному ID. Если отсутствует:
   INSERT users, telegram_accounts, registration_sessions; иначе загрузить
   и проверить существующие записи. Не принимать ID от frontend.
5. Если указан совпадающий старый context, отозвать старую сессию в той же
   транзакции. Новый запуск без context не отзывает сессию чужой вкладки.
6. INSERT auth_sessions, auth_token_keys, consumed_proofs; получить
   RegistrationState с актуальными данными; подтвердить COMMIT. Только после
   подтверждения коммита API устанавливает cookie. Секрет 32 случайных байта
   существует только в памяти запроса и cookie; в YDB исключительно digest.
   Никакого исходного initData, сырого токена, username или профиля Telegram.

### Конкурентность и retry

- Два запроса с одним proof: обе транзакции читают один ключ consumed_proofs;
  максимум одна может вставить и зафиксировать этот PK. После подтверждённого
  конфликта loser повторно читает актуальное состояние: 409 без matching
  cookie; допустимый retry с matching активной cookie возвращает состояние.
- Два разных proof одного Telegram ID: конфликт PK telegram_accounts/
  прочитанного отсутствующего ключа. Повтор всей транзакции увидит
  существующего пользователя. Не повторять отдельный INSERT вслепую;
  rollback всех ранее созданных строк.
- UPDATE профиля одновременно с отзывом: обе операции читают авторизационную
  запись в serializable transaction; одна логически предшествует другой.
  Если отзыв раньше, повтор операции получает 401. Имя и next_step
  изменяются атомарно. Последняя сериализованная валидная запись имени
  определяет результат, одинаковое нормализованное имя не меняет timestamps.
- При смене аккаунта/конфликте вкладок все предыдущие гарантии 409 остаются:
  без данных, UPDATE, revocation или Set-Cookie на чужом контексте.
- Не помечать exchange как безусловно idempotent в SDK. Предлагаемый предел:
  до 3 попыток всего (initial + 2 retries), общий monotonic budget 3 секунды
  включая pool acquire, query/commit и backoff, короткий jitter; проверить
  реальное поведение таймаутов SDK на изолированной YDB. На каждой попытке
  новый serializable transaction и повторная проверка текущего времени,
  proof age, session expiry, ownership/context, всех guard reads.
  Повторять подтверждённый ABORTED/откат из-за конкурентного конфликта.
  PRECONDITION_FAILED классифицировать после отката новой точечной проверкой
  ожидаемых ключей: consumed proof -> replay semantics, существующий
  Telegram ID -> create-or-get retry, случайный UUID/token collision ->
  ограниченное создание нового кандидата; необъяснимый constraint failure
  -> безопасный internal_error. Не парсить текст исключения как источник
  авторизационного решения. Доменную ошибку не retry.
- При неизвестном результате commit (timeout/transport/UNDETERMINED),
  исчерпании бюджета или отсутствии YDB вернуть существующий
  dependency_unavailable 503 без Set-Cookie; не утверждать, что запись
  отменена, не повторять потенциально завершившийся обмен вслепую.
  Если commit произошёл, proof останется потреблённым, новое открытие
  Mini App с новым proof восстанавливает UUID и прогресс; если нет —
  безопасный повтор возможен по обычным правилам. Не восстанавливать
  сырой токен из БД. GET/PUT/DELETE тоже не возвращают ложный успех при
  неопределённом commit.
- Не удалять consumed_proofs, auth_token_keys или auth_sessions в этом
  этапе. TTL отключён. В дальнейшем retention только по отдельному
  согласованию, не раньше proof_valid_until включительно с учётом
  in-flight транзакций. Replay protection не зависит от revocation
  или истечения 24-часовой сессии.

## 4. Слои и безопасность

- domain: существующие VerifiedProof, RegistrationState, нормализация,
  константы и ошибки; добавить storage-neutral AuthSession record.
- application: RegistrationService принимает протокол
  RegistrationStore.run_transaction(callback). Протокол transaction/repository
  включает find_session, find_proof, get_or_create_identity, add_session,
  state, save_name и явный revoke_session; никакого ORM mutation tracking,
  SQLAlchemy imports или PG locks в application. Callback повторяется целиком
  только по правилам выше; никаких внешних побочных эффектов до commit.
- storage/ydb: driver/pool, transaction runner, типизированный repository,
  YQL schema runner и health probe. SDK типы/исключения остаются внутри
  adapter. HTTP endpoints и Telegram adapter не знают деталей YDB.
- PostgreSQL Database/Base/Alembic остаются для общей продуктовой БД.
  Удалить старые PostgreSQL registration repository и ORM models,
  их импорт в Alembic env, тестовые SQL-зависимости регистрации. Не держать
  вторую реализацию или переключатель backend.
- Сохранить cookie, X-Registration-Session-ID, consent gate, HMAC, 5min/30s,
  24h, display_name 1..80, access_scope registration, registration_complete
  false, safe envelope, request ID, Cache-Control и mount behavior.
  Активный OpenAPI должен остаться byte-for-byte неизменным (blob
  041fd414778e8bb255de0ea76e2996fdfab36cef).
- Новые SDK runtime+transitive зависимости фиксируются в requirements.lock
  и requirements-dev.lock, проверяются pip check/lock coverage, Docker,
  Linux Python 3.12. Точный SDK и local-ydb image tag/digest выбрать и
  зафиксировать после проверки совместимости и воспроизводимого теста;
  latest не использовать. Не загружать реальные credentials.
- Новый typed settings: SG_YDB_ENDPOINT, SG_YDB_DATABASE; отдельный
  validated test namespace и отсутствие облачных credentials в test/local.
  Только grpc на разрешённых локальных host (loopback / Compose ydb),
  /local для disposable DB; запрет внешних endpoint/path и произвольных
  DSN/query/credential fallback. Для future nonlocal — grpcs, проверка
  CA/hostname, явные credentials и отдельное утверждение инфраструктуры;
  реальные подключения и облачные ресурсы сейчас не выполнять.
  Не включать test-only registration в staging/production.
- Логирование: не выводить SDK exceptions, YQL parameters, SQL, endpoint,
  database path, credentials, IDs, digests, initData или names. Выключить
  небезопасные driver/transport logging/tracing; разрешены статическая
  категория, статус, число retry, duration, request ID. Ошибки
  конфигурации/драйвера/схемы не раскрывают секреты.

## 5. Readiness и lifecycle

Вместо одного PostgreSQL probe — обязательный composite readiness для
PostgreSQL и YDB, даже когда registration_test_enabled=false.
Обе проверки с ограниченным временем; общий целевой budget <= 5 s
(уточнить по реальному SDK/Compose). YDB проверяет рабочий query и доступность
ожидаемой версии пользовательской схемы (не просто открытый порт;
отдельно сверяется наличие таблиц/ключей при миграции и старте).
Не готова любая БД, отсутствует конфигурация YDB, схема отсутствует
или версия несовместима -> 503 dependency_unavailable с тем же message
"Database unavailable" и request ID; не раскрывать, какая БД, в HTTP.
Системные события различают фиксированные pg/ydb категории.
GET /healthz не зависит от БД и сохраняет {"status":"ok"}.
GET /readyz возвращает ровно {"status":"ok"} только при готовности обеих.
Не вводить новый endpoint и не добавлять поля. Подключения/pools создаются
и освобождаются в текущем lifespan, включая ASGI Mount; временная
недоступность не должна приводить к бессмысленному restart loop.
Неверная/небезопасная конфигурация отклоняется fail closed. Для корректно
сконфигурированной, но недоступной YDB API может стартовать с readiness
503 и восстановиться после возвращения базы. RegistrationService не
обращается к PostgreSQL; отказ PostgreSQL делает readiness красной,
но не создаёт fallback или вторую копию персональных данных.

## 6. Миграция 0002 и переход

На момент review PR #5 открыт, 0002 отсутствует в main, а CI применял
её только к disposable PostgreSQL. Отсутствие применения вне CI следует
подтвердить у владельца/инфраструктурного чата перед изменением истории.
Если подтверждено, после согласования удалить непринятую revision
0002_registration_identity и PostgreSQL registration ORM metadata.
Alembic head снова 0001_foundation; сам Foundation файл не изменять.
Не создавать пустую фиктивную 0002. Старые disposable DB с прежней
ревизией не обновлять по новой истории: создать заново только точно
идентифицированные одноразовые volumes после явного подтверждения их
disposable характера. Не запускать downgrade/drop на внешней БД.
Не переносить даже тестовые записи, сессии или digests: чистый seed.
Если 0002 обнаружена на постоянном стенде или в опубликованной истории,
остановиться: отдельный forward migration/data disposition/rollback
план и разрешение владельца; не переписывать применённую миграцию.

YDB schema: versioned YQL files (предлагается
apps/api/ydb_migrations/0001_registration_identity.yql),
отдельный explicit CLI runner, manifest/checksum и schema_migrations.
DDL в YDB не атомарна пачкой: отдельные идемпотентные шаги, проверка
точного типа/PK/nullable properties каждого существующего объекта
(не считать CREATE IF NOT EXISTS доказательством совпадения), запись
version+checksum только после полного подтверждения схемы.
Одна контролируемая миграционная операция на пустом тестовом экземпляре,
не в API startup; конкурентный запуск мигратора запрещён. После
сбоя повторить и сверить частично созданную схему, не удалять данные.
Drift или неизвестная версия блокируют readiness. Не реализовывать
универсальный destructive downgrade YDB; rollback тестового окружения
через пересоздание только его disposable volumes, а рабочее хранилище
в будущем — forward-compatible schema и отдельный план. Откат приложения
на старую PG-регистрацию после перехода недопустим: gate закрыть, вернуть
совместимый YDB build, не включать старого писателя.

## 7. План реализации после архитектурного утверждения

1. Подтвердить судьбу 0002 и фиксацию архитектурного split; согласовать
   состав схемы, семантику readiness и retry, версию SDK/server.
2. Отделить domain session record и транзакционный storage port; написать
   тесты инвариантов. Реализовать YDB adapter и версионируемую schema.
3. Заменить PostgreSQL registration path полностью, удалить старые ORM/
   repository и непринятую 0002 только после подтверждения условий выше.
4. Подключить YDB settings/lifespan и dual readiness, безопасные логи.
5. Изолированная local-ydb + PostgreSQL в Compose и GitHub Actions,
   loopback-only ports; использовать официальную local-ydb image
   (закреплённая версия/digest), отсутствие внешних сервисов и платных вызовов.
   SDK readiness, explicit schema bootstrap, deterministic fixture data.
   Сохранить CI lock, lint, mypy, migration round trip, OpenAPI, Docker и
   gateway из PR #7. Никаких skip для обязательной YDB integration в CI.
6. Согласовать с архитектурным, frontend и инфраструктурным чатами новый
   backend SHA и изменение тестовой топологии: два изолированных контейнера,
   обе схемы до readiness, HTTPS browser acceptance на прежнем контракте.
   Прежний review base PR #6 обновляет его владелец, не backend самостоятельно.
   PR #7 deployment smoke должен проверять обе БД; не трогать его ветку.
   Никакого live deployment без отдельного согласования.
7. Полный review, результаты и SHA в PR #5. Не сливать самостоятельно.

## 8. Acceptance criteria

- Все существующие 80 регрессионных случаев, адаптированные к YDB,
  включая 4 registration endpoints, name, restore, consent, cookie/context,
  replay, expiry, logout, concurrency, privacy, ASGI Mount/no-store/no redirect.
- Реальный официальный SDK + настоящая isolated local-ydb, а не только fake:
  parallel same/distinct proof из нескольких независимых sessions/pools,
  один user/account/progress и ровно одна сессия на proof; forced rollback
  после частичных inserts без сирот; retry after ABORTED, duplicate PK,
  token/UUID collisions, missing/corrupt guards, uncertain commit no cookie,
  session revocation/write race, proof expiration during retry,
  повторный вход после restart API. Проверить обе стороны ambiguous commit
  контролируемым fault injection без реальных секретов.
- Проверка UUID/Uint64/String/Timestamp/Unicode round trip, строгих null/
  reference invariants, запрета updates для guards, неочистки proof после
  revoke/expiry; повторная схема v0001, checksum/drift/partial DDL.
- PG Alembic только foundation, отсутствуют четыре персональные таблицы и
  registration writes. Проверка registration работает через YDB без
  использования PostgreSQL даже при его отказе. Не выдавать новые права.
- Readiness matrix: PG up/YDB up -> 200; PG down only, YDB down only,
  both down, missing/incompatible schema/config -> 503; recovery -> 200,
  /healthz 200 всегда при живом процессе. Без изменения OpenAPI,
  без чувствительных данных в ответах и логах.
- Lock coverage, pip check, Ruff, mypy, Pytest, migrations/schema validation,
  OpenAPI byte equality, Docker smoke, clean checkout. Браузерный TLS/
  cross-tab acceptance — совместная проверка с FE, не объявлять пройденной
  без фактического запуска.

## 9. Решения на согласование

A. Четыре основные таблицы + две PK guard tables + schema_migrations;
   canonical Utf8 UUID, Uint64 Telegram ID, binary digest и UTC Timestamp.
B. Serializable transaction callback; bounded retry, ambiguous commit 503,
   без повторной выдачи секрета и TTL.
C. Отказ от PG registration storage, удаление unpublished 0002 только при
   подтверждении отсутствия постоянных применений; без backfill.
D. Две обязательные БД в readiness даже при disabled registration;
   отдельная YDB schema readiness; никаких изменений OpenAPI.
E. Официальный SDK и local-ydb pinned versions после проверки;
   исключительно disposable environment, координация с PR #6 и #7.
F. Обновить архитектурные документы после принятия проекта; не начинать
   функциональную реализацию до явного согласования.

## Официальные технические источники

- https://ydb.tech/docs/en/concepts/transactions
- https://ydb.tech/docs/en/dev/example-app/python/
- https://ydb.tech/docs/en/recipes/ydb-sdk/retry
- https://ydb.tech/docs/en/reference/ydb-sdk/error_handling
- https://ydb.tech/docs/en/concepts/datamodel/table
- https://ydb.tech/docs/en/yql/reference/syntax/insert_into
- https://ydb.tech/docs/en/concepts/query_execution/secondary_indexes
- https://ydb.tech/docs/en/reference/docker/start
- https://ydb.tech/docs/en/reference/docker/tags

Статус проверки: прочитан текущий код и документация, подтверждены
GitHub refs; модель и план не исполнялись. SDK/DDL/CI и все интеграционные
проверки YDB остаются следующей стадией после утверждения. Реальные БД,
инфраструктура и frontend не изменялись.
