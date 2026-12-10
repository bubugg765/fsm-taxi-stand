# Архитектура: как устроен фронт такси и где в нём FSM

Документ описывает текущую архитектуру по коду, без предположений: что вызывает
фронт, как включается FSM-режим, где шов между ним и legacy, и что из этого
сейчас работает. Разделы идут от общего к конкретному, ссылки — файл:строка.

## 1. Слои

Снизу вверх, как это реально собрано:

1. **Core (legacy PHP, `ibronevik.ru/taxi/c/0`)** — единственный, кто хранит заказ
   по-настоящему. Действия идут одним маршрутом: `POST /drive/get/{b_id}`,
   `form-encoded`, параметр `action` = `set_performer` / `set_arrive_state` /
   `set_start_state` / `set_complete_state` / `set_cancel_state`. Состояние
   водителя — `c_state`, заказа — `b_state`. Код посадки — `b_driver_code`
   (`src/API/order.ts:538-545,822-845`).

2. **Platform Interface Runtime** (`src/platform/`) — слой, который должен
   работать с FSM вместо прямых вызовов core. Состоит из адаптеров:
   - `FsmTaxiCommandTransport` — отправка команд;
   - `FsmDriverSnapshotTransport` / `FsmOrderSnapshotTransport` — первичный
     снапшот и WebSocket;
   - `FsmCommandStatusTransport` — опрос статуса выполнения;
   - `DriverCommandCompletionWaiter` — ожидание смены состояния и таймаут.

3. **FSM-платформа (сервер)** — каталог intent с проверкой ролей, инстансы
   команд, снапшоты, realtime. Контракт описан в присланных ТЗ
   (`docs/TASK_CORE_001_COMMAND_COMPLETION.md`, `docs/TASK_PI_001_QUERY_REALTIME.md`),
   реализации в присланных архивах нет.

4. **Домен-картридж `taxi`** — граф: 12 состояний, 21 переход, guard-функции
   `can_cancel_order` / `can_start_ride` / `can_select_candidate`.

## 2. Как фронт выбирает режим

Выбор — только по переменным окружения, на старте:

```
FsmTaxiCommandTransport.ts:115-126
  createConfiguredFsmTaxiCommandTransport():
      apiUrl = env.REACT_APP_FSM_API_URL?.trim()
      if (!apiUrl) return null
```

`DriverMapGateway` получает транспорт параметром (`DriverMapGateway.ts:111`);
если транспорт `null`, `arrive/start/confirmBoarding/finish` уходят в legacy
`cancelDrive`-подобные вызовы. Аналогично гейтится снапшот
(`FsmDriverSnapshotTransport.ts:74-79`) и пассажирский UI
(`src/pages/Passenger/fsmFeature.ts`, `REACT_APP_PASSENGER_UI_FSM`).

Следствия, важные для приёмки:

- FSM-режим **выключен по умолчанию**;
- при пустом адресе деградация **тихая**: ни ошибки, ни тоста, пользователь
  видит рабочий legacy и не знает, что FSM не задействован;
- включённый, но недоступный сервер даёт `FAILED` и `FSM_COMMAND_HTTP_*`, при
  этом заказ в core остаётся в прежнем состоянии — расхождение фронта и core.

## 3. Поток команды (FSM-режим)

1. UI-действие → `DriverMapGateway` → `serverIntentFor(action)`
   (`DriverMapGateway.ts`, таблица intent'ов).
2. `POST /api/commands/taxi/order/{id}`, заголовки `Authorization: Bearer`,
   `Idempotency-Key: commandId`, тело
   `{schemaVersion, commandId, correlationId, intent, payload}`.
3. `202` — принято (`accepted`, `instanceId`, `status: PENDING`); `200` —
   дубль по ключу идемпотентности.
4. `DriverCommandCompletionWaiter` опрашивает `GET /api/commands/{instanceId}`
   до `COMPLETED` / `FAILED` / `TIMEOUT` / `CANCELLED`; успех — только
   `COMPLETED`. `initialyCompleted` позволяет считать шаг выполненным, если
   состояние уже «выше» ожидаемого.
5. Ожидаемые состояния снапшота для водителя:
   `order_driver_arrived`, `order_in_ride`, `order_completed`,
   `order_cancelled`, `ride_interrupted`
   (`DriverCommandCompletionWaiter.ts:341`).

Ключевое: **`202` — не успех**. Именно разрыв между «принято» и «выполнено»
закрывает endpoint статуса, и именно его приёмка обязана проверять отдельно.

## 4. Intent'ы и роли

| intent | действие графа | роль | payload |
|---|---|---|---|
| `driver_arrived` | `order_arrive` | driver | — |
| `ride_started` | `order_start` | driver | `boardingCode` |
| `ride_finished` | `order_finish` | driver | — |
| `cancel_requested` | `order_cancel_by_client` | passenger | `reason` |

`cancel_requested` от роли водителя отдаёт `403 Role cannot execute intent
cancel_requested` — водительская отмена остаётся на legacy `cancelDrive`
(`TASK-FE-003 (5).diff`, тест транспорта). Это осознанное ограничение, а не
баг: тесты водительской отмены через Command API гонять нельзя.

`(4)` — ранняя версия диффа, в ней intent уходил сырым `driver.order.arrive`;
актуальна `(5)`.

## 5. Серверные инварианты

- Смена состояния — только транзишн графа; иначе `No transition for {action}
  from {state}` и запись в журнал ошибок, HTTP при этом `200` (ошибка видна
  через статус инстанса, не через код ответа).
- Guard'ы: отмена запрещена в `in_ride` и в терминальных состояниях; старт —
  только из `driver_arrived`; выбор кандидата — только пока голосование открыто.
- `availableActions` считает сервер, клиент их не выводит.
- Роли проверяются до исполнения.

## 6. Слабые места текущей сборки

1. **Два независимых писателя.** Legacy-путь и FSM пишут в core порознь;
   синхронизация — руками. При падении команды core и FSM расходятся, отката нет.
2. **Реализации Command API нет** ни в одном присланном репозитории: только ТЗ
   со статусом APPROVED. Сервер жил на машине автора.
3. **`/drive/get` без GPS-охраны.** `set_complete_state` из середины поездки
   проходит; `trip-finish.spec.ts` ловит это ожиданием `c_state`, а не отказом.
4. **Статус `TIMEOUT` не различает «сервер не ответил» и «переход не случился»** —
   оба класса приходят как неуспех без причины.
5. **Тихая деградация** (§2): выключенный FSM не отличим от включённого в UI.

## 7. Что делает стенд

Стенд (`stand/`) реализует именно §3-§5 на своём сервере, чтобы поведение
фронта можно было проверять без сервера автора:

- `stand/graph.py` — граф из `taxi-layer` как данные (состояния, переходы,
  guard'ы, intent-каталог с ролями);
- `stand/app.py` — шесть путей фронта, коды `202`/`200`/`403`/`422`/`401`,
  машина статусов `PENDING → PROCESSING → COMPLETED|FAILED|TIMEOUT|CANCELLED`;
- `stand/core.py` — реальный HTTP к core теми же формами, что и фронт;
- `stand/db.py` — SQLite: заказы, инстансы, журнал переходов, журнал ошибок.

Стенд — не сервер заказчика. Он проверяет фронт и граф, но не реализацию
платформы: HMAC, тенанты, снапшоты-through-WebSocket и арендатор в нём
упрощены.
