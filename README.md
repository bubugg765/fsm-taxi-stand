# Стенд Command API такси (на ядре FSM Platform)

Стенд, который отвечает фронту такси по FSM-протоколу вместо сервера, жившего на
машине автора. Нужен, чтобы проверять фронт, граф и контракт, пока серверной
реализации нет: в присланных архивах есть только ТЗ, реализации `/api/commands`
нет нигде.

Реализует ровно то, что зовёт фронт: команды, статусы, снапшоты. Платформу
целиком (тенанты, HMAC, WS, песочницы доменов) не реализует — это стенд, а не прод.

## Что добавлено к платформе

```
stand/graph.py        граф заказа: 12 состояний, 21 переход, guard'ы, каталог intent с ролями
stand/app.py          HTTP: POST /api/commands/taxi/order/{id}, GET /api/commands/{instanceId},
                      GET /api/realtime/snapshot/taxi/{order,driver}/{id}
stand/core.py         вызовы core теми же формами, что и фронт (POST /drive/get/{id}, action=set_*)
stand/db.py           SQLite: заказы, инстансы команд, журнал переходов, журнал ошибок
scripts/smoke.py      смоук: позитивы и негативы по графу, core замокан
scripts/gen_paths.py  генерация путей из графа (покрытие вместо ручных сценариев)
docs/                 архитектура, контракт, граф, сгенерированные пути
```

Источник графа — `taxi-layer/domains/taxi/fsm_spec.py` из присланного архива,
имена intent и ролей — из `TASK-FE-003 (5).diff`.

## Запуск стенда

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-stand.txt
export CORE_API_URL=https://ibronevik.ru/taxi/c/0
python -m uvicorn stand.app:app --port 8101
```

| переменная | по умолчанию | смысл |
|---|---|---|
| `CORE_API_URL` | `https://ibronevik.ru/taxi/c/0` | база core |
| `CORE_TIMEOUT` | `15` | таймаут core, сек |
| `COMMAND_TIMEOUT_S` | `30` | таймаут исполнения команды |
| `STAND_DB` | `stand.db` | файл SQLite |

### Тестовый заказ за одну команду

```bash
.venv/Scripts/python scripts/new_test_order.py          # создать заказ в core и напечатать curl
.venv/Scripts/python scripts/new_test_order.py --run    # создать и прогнать весь сценарий
.venv/Scripts/python scripts/new_test_order.py 6218     # привязать существующий b_id
```

Скрипт регистрирует в core клиента и водителя, создаёт заказ через `api/v1/drive`
(дата подачи в формате core `…+03:00`, оплата наличными) и связывает его с заказом стенда.
`scripts/link_order.py <b_id>` — только привязка уже существующего заказа.

Действия идут в `POST /api/v1/drive/{b_id}`; ответ core отдаёт без `data`, состояние
стенда ведётся по своему графу (`stand/graph.py`).

## Проверка

```bash
.venv/Scripts/python scripts/smoke.py      # 18 проверок, core замокан: 18 PASS
.venv/Scripts/python scripts/gen_paths.py  # пути из графа: 47 путей, 135 негативов
.venv/Scripts/python scripts/core_state_check.py  # цикл с чтением состояния в core
```

Смоук покрывает 202 на новой команде, 200 duplicate на повторе ключа, 403 на
чужую роль, 422 на неизвестный intent, 401 без токена, полный проход
created → waiting → assigned → arrived → in_ride → completed, отмену клиентом и
негативы (finish из created, start без arrive, отмена в поездке с проверкой, что
состояние не сдвинулось).

## Ограничения стенда

Отчёт по проверке против живого core (что доказано, что нет): `reports/core-state-2026-12-11.md`.

- водительская отмена через Command API проверяется только отдельным стендовым
  интентом `driver.order.cancel`; пассажирским `cancel_requested` водитель получает 403;
- GPS-охрана финиша живёт в core, стенд её не эмулирует;
- `TIMEOUT` ставится по времени, класс «сервер не ответил» не разведён;
- токены — плоские строки в SQLite, без подписи и срока.

Подробности: `docs/ARCHITECTURE.md`, `docs/CONTRACT_command_api.md`, `docs/GRAPH.md`.

---

# Платформа (унаследовано от исходного репозитория)

Автономная FSM Platform с доменами-картриджами. Норматив: [`fsm-platform-domain-requirements.md`](fsm-platform-domain-requirements.md).

Метафора «приставка»:

| Путь | Роль |
|------|------|
| `input/` | Входящие интерфейсы (Telegram webhook, …) |
| `output/` | Исходящие интерфейсы (Telegram send, …) |
| `fsm_platform/` | Сама приставка (FSM runtime, worker, HTTP Public API) |
| `domains/` | Картриджи |

## Структура

| Путь | Назначение |
|------|------------|
| `fsm_platform/core/` | Runtime декларативного FSM |
| `fsm_platform/host/` | Engines, worker (+ outbox), side-effects, HTTP |
| `input/` | Controllers / adapters → Public API |
| `output/` | Доставка наружу из `platform_outbox` |
| `domains/` | Картриджи + `bootstrap.py` |
| `sql/platform/` | DDL platform DB |
| `sql/domain/` | Миграции / граф domain DB |
| `main.py` | Entrypoint API (`uvicorn main:app`) |
| `fsm_worker.py` | Worker: FSM instances + outbox delivery |

Пакет назван `fsm_platform` (snake_case для import), не `FSM_Platform`.

## Быстрый старт

```bash
# schema (platform DB)
mysql … < database/sql/platform/001_platform_schema.sql
# or additive upgrade on existing DB:
python database/apply_tenant_auth.py

# env
# platform: .env (см. .env.example) — TENANT_AUTH_SECRET, PLATFORM_ADMIN_TOKEN, …
# domain: domains/courier/.env (см. domains/courier/.env.example)
# tenant onboarding: register → login → DOMAIN_ADMIN_TOKEN → domains → secrets → connect

# domain service
uvicorn domains.courier.main:app --host 127.0.0.1 --port 8100

# platform API
uvicorn main:app --host 127.0.0.1 --port 8000

# worker (обычно поднимается через POST /v1/{service_id}/connect)
python fsm_worker.py
```

### Tenant auth (кратко)

1. `POST /v1/auth/register` → verify email → `POST /v1/auth/login`
2. `POST /v1/tenant/admin-tokens` (Bearer access) → raw `DOMAIN_ADMIN_TOKEN`
3. `POST /v1/tenant/domains` + `X-Admin-Token` → `service_id`
4. `PUT /v1/{service_id}/secrets` → `POST /v1/{service_id}/connect`
5. Live check: `python tools/tenant_e2e.py --contract-base-url …` (см. args)

### Telegram-уведомления

1. Фронт (после логина): `GET /input/telegram/{service_id}/link?user_id=<id>` → URL вида
   `https://t.me/<bot>?start=u{id}_{sig}`
2. `setWebhook` бота → `POST /input/telegram/{service_id}/webhook`.
3. Пользователь открывает ссылку → бот получает `/start` с payload → пишется `telegram_chat_id`.
4. Прогресс заказа: effect → `platform_outbox` → `fsm_worker` → Bot API.
5. Шаблоны: `domains/courier/notifications.py`.
   Секреты арендатора: `domain_secrets` (`TELEGRAM_BOT_TOKEN`, …).
   Dev без сети: `TELEGRAM_DRY_RUN=1` (process-wide в platform `.env`).

## Тесты без БД

```bash
python -m unittest tests.test_tenant_auth -v
python -m pytest tests/test_fsm_platform_unit.py -q
```
