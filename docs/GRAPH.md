# Граф заказа

Граф взят из `taxi-layer/domains/taxi/fsm_spec.py` (12 состояний, 21 переход) и
перенесён в `stand/graph.py` как данные: строки состояний, переходы с guard'ами,
каталог intent с ролями. Ничего не досочинено — сверять по исходнику.

## Состояния

| состояние | терминальное | смысл |
|---|---|---|
| `order_created` | | стартовое, заказ опубликован |
| `order_vote_waiting_candidates` | | идёт голосование водителей |
| `order_vote_driver_assigned` | | кандидат выбран, едет |
| `order_vote_no_show` | + | выбранный не приехал |
| `order_driver_assigned` | | назначен напрямую или по офферу |
| `order_driver_arrived` | | водитель на месте |
| `order_in_ride` | | поездка идёт |
| `order_completed` | + | завершена |
| `order_cancelled` | + | отменена |
| `order_expired` | + | истекла |
| `ride_interrupted` | + | поездка прервана |
| `order_offer_waiting` | | разослан оффер |

## Переходы

| действие | из | в | guard |
|---|---|---|---|
| `order_publish_vote` | created | vote_waiting | — |
| `order_select_candidate` | vote_waiting | vote_assigned | `can_select_candidate` |
| `order_release_candidate` | vote_assigned | vote_waiting | — |
| `order_no_show` | vote_assigned | vote_no_show | — |
| `order_assign_direct` | created | driver_assigned | — |
| `order_publish_offer` | created | offer_waiting | — |
| `order_select_offer` | offer_waiting | driver_assigned | — |
| `order_arrive` | vote_assigned, driver_assigned | driver_arrived | — |
| `order_start` | driver_arrived | in_ride | `can_start_ride` |
| `order_finish` | in_ride | completed | — |
| `order_cancel_by_client` | created, vote_waiting, vote_assigned, driver_assigned, driver_arrived, offer_waiting | cancelled | `can_cancel_order` |
| `order_expire` | created, vote_waiting, offer_waiting | expired | — |
| `order_interrupt_ride` | in_ride | ride_interrupted | — |

## Guard'ы

`can_start_ride` — только из `order_driver_arrived`; в остальных состояниях
текст отказа «Стартовать можно только после прибытия».

`can_cancel_order` — запрет из `order_in_ride` и из терминальных состояний
(«Отмена недоступна в поездке», «Заказ уже завершён»).

`can_select_candidate` — только пока голосование открыто.

## Intent'ы фронта

| intent | действие | роль |
|---|---|---|
| `driver.order.arrive` | `order_arrive` | driver |
| `driver.order.start` | `order_start` | driver |
| `driver.order.confirm_boarding` | `order_start` | driver |
| `driver.order.finish` | `order_finish` | driver |
| `driver.order.cancel` | `order_cancel_by_client` | driver |
| `cancel_requested` | `order_cancel_by_client` | passenger |
| `publish_vote` | `order_publish_vote` | passenger |
| `select_candidate` | `order_select_candidate` | passenger |
| `publish_offer` | `order_publish_offer` | passenger |

Фронт (`DriverMapGateway`) зовёт `driver.order.*` и `cancel_requested`; остальные нужны тестам,
чтобы доводить заказ до нужного состояния без ручных SQL.

Отмена клиентом доступна из шести состояний, поэтому одна проверка «отмена из
created» не покрывает переход: нужен либо полный проход, либо отдельные прогоны
на каждое из шести. Отсюда генератор путей.

## Покрытие

`scripts/gen_paths.py` обходит граф от `order_created` до терминальных состояний
и даёт 47 путей (294 шага) плюс 135 негативов «действие из состояния, где
перехода нет». Файл: `docs/generated_paths.json`. Пути детерминированы и
пересчитываются из графа, поэтому при правке графа покрытие меняется вместе с ним.
