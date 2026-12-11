# Проверка цикла заказа против живого core: что доказано, что нет

Дата: 11.12.2026. core: `https://ibronevik.ru/taxi/c/0`. Стенд: `127.0.0.1:8101`.
Сырой лог: `reports/raw_core_state_1234.log`.

## Метод

Заказ создаётся в core скриптом `scripts/new_test_order.py` (регистрация клиента и
водителя в core, `POST /api/v1/drive`), привязывается к заказу стенда, затем по шагам
через Command API стенда идут `publish_vote`, `select_candidate`, `driver.order.arrive`,
`driver.order.start`, `driver.order.finish`. После каждого шага читается состояние
заказа **в core** через `POST /api/v1/drive/get/{b_id}` токеном водителя.
Скрипт: `scripts/core_state_check.py`.

Проверка состояния в core: `b_state`, `b_confirm_state`, `c_state`, `b_driver_code`,
`b_performer`. `booking_states` по описанию API: 1 создана, 2 подтверждена/в работе,
3 завершена, 4 отменена.

## Результат

| Шаг | Статус команды | Состояние в core до → после | Состояние стенда |
|---|---|---|---|
| голосование | COMPLETED | `b_state` 1 → 1 | `order_vote_waiting_candidates` |
| выбор водителя | COMPLETED | `b_state` 1 → 1 | `order_vote_driver_assigned` |
| подъехал | COMPLETED | `b_state` 1 → 1 | `order_driver_arrived` |
| посадка | COMPLETED | `b_state` 1 → 1 | `order_in_ride` |
| завершение | COMPLETED | `b_state` 1 → 1 | `order_completed` |

Полный лог заказа стенда 16 / core 6224:

```
клиент публикует голосование: COMPLETED | core {'b_state': '1', 'b_confirm_state': 1, 'c_state': None, 'b_driver_code': None, 'b_performer': None} -> то же | стенд order_vote_waiting_candidates
клиент выбирает водителя: COMPLETED | core {'b_state': '1', ...} -> то же | стенд order_vote_driver_assigned
водитель подъехал: COMPLETED | core {'b_state': '1', ...} -> то же | стенд order_driver_arrived
посадка: COMPLETED | core {'b_state': '1', ...} -> то же | стенд order_in_ride
завершение: COMPLETED | core {'b_state': '1', ...} -> то же | стенд order_completed
ИТОГ: ok
```

Дополнительно: заведено тестовое авто (`c_id` 1682, А123ВС77), `set_performer`
вызван напрямую в core с `action=set_performer`, `performer=1`, `b_driver_code=3`,
`data={"c_id": 1682, "c_payment_way": 1}`. Ответ `200 {"sql": "SET @u_id_b = 2815"}`,
`b_driver_code` в заказе остался пустым, `b_state` не изменился.

## Доказано

- Все действия доходят до core, core их принимает с кодом 200, ошибок не отдаёт.
- Граф стенда исполняется (переходы, guard'ы, роли, журнал, таймеры, снапшоты).
- Контракт регистрации и создания заказа воспроизведён полностью: `POST /api/v1/register/`,
  `POST /api/v1/drive` (дата подачи только с `+03:00`, иначе `wrong booking datetime`).
- Чтение заказа из core работает: `POST /api/v1/drive/get/{b_id}` отдаёт JSON.
  Путь `/drive/get/{b_id}` без `api/v1` на этом контуре отдаёт HTML-страницу формы.

## Не доказано

- Изменение состояния заказа в core: `b_state` не двигается ни на одном шаге,
  `b_driver_code` не записывается.
- Что `set_performer` в core вообще исполняется: ответ содержит только SQL-строку,
  поля заказа не меняются даже с `c_id` и кодом.
- Соответствие состояний стенда состояниям `booking_states` core. Сейчас это
  независимые модели.

## Работает только на стенде

Собственное хранилище (SQLite), журнал команд и ошибок, снапшоты, проверка ролей,
guard'ы, таймеры, привязка заказа к `b_id`. Core получает действия, но не является
источником истины для стенда.

## Чего не хватает, чтобы дожать

1. Порядок и права для `set_performer`, `set_start_state`, `set_complete_state`:
   какой ролью дёргать, нужен ли админ-токен, нужна ли предварительная пара
   `set_confirm_state` / `set_waiting_time`.
2. Какие поля заказа считаются состоянием: `booking_states` 1–4 или отдельные
   `b_confirm_state`, `b_arrive_state`, `b_start_state`, `b_complete_state`.
3. Боевой ли статус `b_driver_code` (коды 1–9) или правило стенда.

## Артефакты

- `scripts/new_test_order.py` — создание и привязка заказа в core.
- `scripts/core_state_check.py` — прогон с чтением состояния из core.
- `stand/core.py` — клиент core (адреса с завершающим слешем, `api/v1`).
