# Контракт Command API (стенд)

Значения и коды повторяют то, что зовёт фронт (`FsmTaxiCommandTransport.ts`,
`FsmCommandStatusTransport.ts`) и что описано в `TASK_CORE_001_COMMAND_COMPLETION.md`.

## POST /api/commands/taxi/order/{orderId}

Заголовки:

```
Authorization: Bearer <token>        обязательно
Idempotency-Key: <commandId>         обязательно
Content-Type: application/json
```

Тело:

```json
{
  "schemaVersion": "1.0",
  "commandId": "cmd-<uuid>",
  "correlationId": "corr-<uuid>",
  "intent": "driver.order.confirm_boarding",
  "payload": {"boardingCode": "3"}
}
```

Intent'ы — как их шлёт клиент: `driver.order.arrive`, `driver.order.start`,
`driver.order.confirm_boarding`, `driver.order.finish`, `cancel_requested`
(пассажир); `driver.order.cancel` принимается и от водителя.

Ответы:

| код | тело | смысл |
|---|---|---|
| 202 | `{accepted:true, duplicate:false, instanceId (целое), status:"PENDING", intent}` | новое исполнение |
| 200 | `{accepted:false, duplicate:true, instanceId, status, intent}` | повтор по тому же ключу, второй раз не исполняется |
| 401 | `{code:"FSM_UNAUTHORIZED"}` | нет или неизвестен токен |
| 403 | `{code:"FSM_COMMAND_FORBIDDEN", message:"Role cannot execute intent ..."}` | intent не для этой роли |
| 422 | `{code:"FSM_COMMAND_PROTOCOL_ERROR", intent}` | неизвестный intent |

`202` и `200 duplicate` — **не** успех выполнения.

## GET /api/commands/{instanceId}

```json
{"instanceId": 12, "intent": "driver.order.start", "status": "COMPLETED", "errorCode": null, "errorMessage": null}
```

Статусы: `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, `TIMEOUT`, `CANCELLED`.
Успех — только `COMPLETED`. При `FAILED` в `error` лежит причина: `No transition
for {action} from {state}`, текст guard'а или ошибка core.

`TIMEOUT` ставится по `COMMAND_TIMEOUT_S` (по умолчанию 30 с), если исполнение
не завершилось.

## GET /api/realtime/snapshot/taxi/order/{orderId}

```json
{
  "schemaVersion": "1.0",
  "orderId": 1,
  "coreOrderId": 555,
  "state": "order_driver_arrived",
  "bState": 2,
  "cState": 3,
  "availableActions": ["confirmBoarding", "cancel"],
  "updatedAt": "2026-12-10 15:40:00"
}
```

`availableActions` считает сервер по графу от текущего состояния; клиент их не
выводит.

## GET /api/realtime/snapshot/taxi/driver/{userId}

Агрегат водителя: все незавершённые заказы в форме выше.

## Служебное (только стенд)

| путь | зачем |
|---|---|
| `POST /stand/user` | завести локального актора с ролью и токеном |
| `POST /stand/order` | создать заказ в core формой фронта и связать mapping |
| `GET /health` | живость |
