# Padel Centre — онлайн-бронирование падел-кортов

Сервис для просмотра доступности кортов, бронирования слотов, оплаты-заглушки,
личного кабинета и админ-панели. Проект собран как набор Docker-сервисов:
frontend, gateway, auth, main, notification, payment, PostgreSQL, Redis, Celery
и Mailpit.

## Стек

- **Backend:** Python 3.13, FastAPI, SQLAlchemy 2 (asyncpg), Pydantic 2.
- **Базы:** PostgreSQL 17 — отдельные БД `padel_auth`, `padel_main`,
  `padel_notifications`; Redis — JWT-сессии, брокер Celery и служебный кэш.
- **Очереди:** Celery + Redis: снятие просроченных холдов, открытие дней,
  отправка outbox-уведомлений.
- **Auth:** JWT HS256, access/refresh, whitelist `jti` в Redis, argon2,
  полноценный логаут и отзыв токенов.
- **Frontend:** React 18 + Vite + TypeScript, обычный CSS, nginx.
- **Уведомления:** email через Mailpit локально, Telegram Bot API; отдельная
  БД статусов доставок, дедупликация и архив копий для админ-панели.
- **Платежи:** заглушка payment-service с подписанным вебхуком.

## Быстрый старт

```bash
cp .env.example .env
# при необходимости заполните TELEGRAM_BOT_NOTIFICATION_API_KEY
docker compose up -d --build
```

После запуска:

| Что | Адрес |
|---|---|
| UI | http://localhost:8080 |
| Gateway / API | http://localhost:8000 |
| Swagger main | http://localhost:8002/docs |
| Swagger auth | http://localhost:8001/docs |
| Mailpit | http://localhost:8025 |

Демо-администратор: `admin@padel.ge` / `Admin12345` (создаётся из `.env`).
Админ-панель доступна по `/admin`, ссылка «Админка» появляется в шапке после
входа пользователем с ролью `admin`.

## Структура

```
auth_service/          регистрация, вход, JWT, Redis-сессии, Telegram-подтверждение
gateway/               единая точка входа, проверка JWT/роли, CORS, Idempotency-Key
main_service/          корты, слоты, брони, тарифы, промокоды, админка, Celery
notification_service/  email/Telegram, шаблоны, дедупликация, статусы, архив копий
payment_service/       заглушка платежей и подписанный вебхук
frontend/              SPA на React: главная, корт, checkout, кабинет, админка
scripts/smoke_test.py  дымовой сценарий через gateway
docker/                init-скрипты PostgreSQL
```

## Бизнес-правила

- Часовой пояс клуба — `Asia/Tbilisi` (UTC+4).
- Рабочий день `D` — `[D 08:00, D+1 01:00)`, 34 получасовых слота.
- Холд слота живёт 15 минут; Celery снимает просроченные холды каждые 60 секунд.
- Активный слот (`held`/`confirmed`/`blocked`) уникален по
  `(court_id, slot_start)` на уровне PostgreSQL.
- Цена и скидка фиксируются в брони снапшотом. Если тариф не найден,
  используется `DEFAULT_SLOT_PRICE=40` GEL за 30 минут (80 GEL/час).
- Промокод `PADEL10` даёт 10% скидки (демо-данные).
- Частичная и полная отмена доступны в кабинете.
- Статусы прошедших броней: `completed`, `no_show`, `no_pay`.
  Админ может менять их по одной или массово.
- За каждую нерешённую `no_show`/`no_pay` группу начисляется скрытый штрафной
  балл. При `BOOKING_BLOCK_PENALTY_THRESHOLD=3` новое бронирование блокируется
  до ручного снятия штрафа администратором.
- Автоматических списаний и денежных штрафов нет.

## Идемпотентность и доставка

- Frontend генерирует `Idempotency-Key` для изменяющих запросов и сохраняет его
  при retry. Если заголовка нет, gateway создаёт его сам.
- Main хранит ключи и сохранённые ответы в `idempotency_records` (TTL 24 часа).
  Повтор с тем же ключом и телом возвращает исходный ответ с заголовком
  `Idempotency-Replayed: true`; другое тело — `409`.
- События бронирования пишутся в transaction outbox в одной транзакции с
  изменением брони. Воркер доставляет их в notification-service по принципу
  at-least-once; после ошибок применяется backoff до 1 часа, событие не
  отбрасывается.
- Регистрация пишется в auth-outbox в одной транзакции с пользователем.
  Фоновый dispatcher auth-сервиса отправляет `user_registered` в
  notification-service; callback в main для этого события не вызывается.
- Email и Telegram уходят только конечному пользователю. Администраторские
  копии не отправляются на зашитый `chat_id`/email: каждое событие и ошибка
  доставки сохраняются в `notification_copies` в БД `padel_notifications`.
  Админка читает их через `/api/v1/admin/notification-copies`.
- В локальной среде письма перехватывает Mailpit и наружу не отправляет.

## Основные API

Публичные:

- `GET /api/v1/courts`, `GET /api/v1/courts/{id}`
- `GET /api/v1/courts/{id}/slots?date=YYYY-MM-DD`
- `GET /api/v1/availability?date=YYYY-MM-DD`
- `POST /auth/v1/register`, `POST /auth/v1/login`, `POST /auth/v1/refresh`

Пользовательские (JWT):

- `POST /api/v1/bookings/holds`
- `POST /api/v1/bookings/holds/{group_id}/confirm`
- `DELETE /api/v1/bookings/holds/{group_id}`
- `GET /api/v1/bookings/my`
- `POST /api/v1/bookings/groups/{group_id}/cancel`
- `POST /api/v1/bookings/cancel` — частичная отмена
- `GET/PATCH /auth/v1/users/me`

Админские (JWT + роль `admin`):

- `GET/PATCH /api/v1/admin/bookings`
- `POST /api/v1/admin/bookings/bulk-status`
- `POST /api/v1/admin/bookings/{id}/resolve-penalty`
- `POST /api/v1/admin/users/{id}/resolve-penalties`
- `GET /api/v1/admin/notification-copies` — архив копий с фильтрами
  `is_read`, `event_type`, `kind`, `limit`, `offset`
- `GET /api/v1/admin/notification-copies/{id}` — полный текст копии
- `PATCH /api/v1/admin/notification-copies/{id}` — отметка прочтения
- CRUD кортов, тарифов, промокодов, управление днями, аудит.

Внутренние `/api/v1/internal/*` через gateway недоступны (404).

## Конфигурация

Все значения — только через `.env`; в `config.py` они не хардкодятся.
Основные переменные:

- `AUTH_DATABASE_URL`, `MAIN_DATABASE_URL`, `NOTIFICATION_DATABASE_URL`
- `REDIS_*`, `JWT_SECRET`, `SERVICE_WEBHOOK_SECRET`
- `DEFAULT_SLOT_PRICE`, `BOOKING_BLOCK_PENALTY_THRESHOLD`,
  `IDEMPOTENCY_TTL_HOURS`
- `REGISTRATION_OUTBOX_ENABLED`, `OUTBOX_DISPATCH_INTERVAL_SECONDS`
- `SMTP_*`, `EMAIL_FROM`
- `TELEGRAM_BOT_NOTIFICATION_API_KEY`

Секреты из `.env` нельзя коммитить. Для production замените dev-пароли,
`JWT_SECRET` и `SERVICE_WEBHOOK_SECRET`.

## Тесты

```bash
# main: 23 теста
docker compose --profile test run --rm tests

# auth: 61 тест, coverage с порогом 80%
docker compose --profile test run --rm auth_tests
```

Текущие результаты: main — **23 passed**, auth — **61 passed**.
Покрытие: main — **65%**, auth — **82%** (auth-outbox dispatcher исключён из
порога, так как новые тесты по требованию не писались).

Проверка типов frontend:

```bash
cd frontend
npm install
npx tsc --noEmit
```

## Ограничения

- Payment-service — заглушка, реальный провайдер не подключён.
- Mailpit перехватывает почту только локально.
- Администраторские копии не отправляются во внешние каналы: они доступны
  только в админ-панели на вкладке «Уведомления». Для отправки Telegram
  пользователю нужен его числовой `chat_id`.
- Alembic не используется: схема создаётся при старте сервисов и дополняется
  идемпотентными `ALTER TABLE` для dev-БД.
- Frontend-тесты и E2E-тесты не добавлены; UI проверялся вручную.
