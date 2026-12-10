# Как устроен фронт такси, где в нём FSM и что не сходится

Срез AS IS на 10.12.2026, ветка `main`. Описываю то, что есть в коде, и чего в
коде не хватает, чтобы связка работала. TO BE здесь нет: что делать с
расхождениями из раздела 7 — отдельное решение, поэтому в разделе 9 они
сформулированы вопросами, а не предложениями.

Границы среза: читал только присланные архивы `taxi-full` и `taxi-layer`. Ни
логов, ни живого сервера, ни `nginx`/`php-fpm` не было, поэтому по 503 на проде и
по GPS-охране финиша ниже стоят наблюдения, а не приговоры.

## 1. Как это собрано

Снизу вверх:

PHP-core на `ibronevik.ru/taxi/c/0` единственный, кто хранит заказ.
Действия идут одним маршрутом `POST /drive/get/{b_id}`, form-encoded, параметр
`action` = `set_performer` / `set_arrive_state` / `set_start_state` /
`set_complete_state` / `set_cancel_state`. Состояние водителя в `c_state`,
заказа в `b_state`, код посадки в `b_driver_code` (`src/API/order.ts:538-545,822-845`).

Выше словарь действий и событий интерфейса (`DRIVER_MAP_ACTIONS`,
`DRIVER_MAP_EVENTS`, `DriverMapGateway.ts:40-60`). UI не знает ни про legacy,
ни про FSM, он знает только `dispatch` и `subscribe`.

Дальше Platform Interface Runtime в `src/platform/`: `registerHandler`,
`dispatch`, `publish`, реестр слушателей. К нему прикручены адаптеры
`FsmTaxiCommandTransport` (отправка команд), `FsmDriverSnapshotTransport` и
`FsmOrderSnapshotTransport` (снапшот по Query, WebSocket, отсев откатов),
`FsmCommandStatusTransport` (опрос статуса) и `DriverCommandCompletionWaiter`
(ожидание смены состояния, две реализации по статусу и по снапшоту).

Сервер FSM должен давать каталог intent с проверкой ролей, инстансы команд,
снапшоты и realtime. Контракт есть в присланных ТЗ
(`docs/TASK_CORE_001_COMMAND_COMPLETION.md`, `docs/TASK_PI_001_QUERY_REALTIME.md`),
реализации в архивах нет.

Внизу домен `taxi`: 12 состояний, 21 переход, guard'ы `can_cancel_order`,
`can_start_ride`, `can_select_candidate`, маппинг триггеров вида
`driver_arrived` → `order_arrive` (`taxi-layer/domains/taxi/processes.py:78-90`).

Писать в core можно двумя путями, напрямую из legacy и через FSM-адаптер. Между
собой они никак не согласованы: два писателя на одну сущность.

## 2. Где включается FSM

Только переменными окружения, на старте:

```
FsmTaxiCommandTransport.ts:115-126
  createConfiguredFsmTaxiCommandTransport():
      apiUrl = env.REACT_APP_FSM_API_URL?.trim()
      if (!apiUrl) return null
```

Транспорт приходит в `DriverMapGateway` параметром (`DriverMapGateway.ts:111`).
Пока он `null`, `arrive`, `start`, `confirmBoarding`, `finish` уходят в legacy
(`:212-218`, `:345-367`). Ожидание по статусу гейтится отдельным флагом
`REACT_APP_FSM_COMMAND_STATUS_ENABLED` (`FsmCommandStatusTransport.ts:94-106`),
без него работает ожидание по снапшоту (`DriverMapGateway.ts:487-499`).
Снапшот водителя включается ключами `REACT_APP_FSM_DRIVER_USER_ID` и
`REACT_APP_FSM_WS_URL` (`FsmDriverSnapshotTransport.ts:73-79`), пассажирский
FSM-UI `REACT_APP_PASSENGER_UI_FSM` или localStorage
`feature.passenger_ui_fsm`, причём localStorage перекрывает env
(`src/pages/Passenger/fsmFeature.ts:1-13`).

Что из этого следует:

- по умолчанию режим выключен, в репозитории нет ни одного `.env`;
- при пустом адресе деградация тихая. Ни ошибки, ни тоста, человек видит
  работающий legacy и не знает, что FSM не задействован;
- если адрес задан, а сервера нет, получим `FAILED` и `FSM_COMMAND_HTTP_*`, а
  заказ в core останется в прежнем состоянии. Фронт и core разъедутся.

## 3. Что происходит с командой

UI дёргает `DriverMapGateway`, дальше `dispatch` с `correlationId` (`:201-219`).
Lifecycle-действия при живом транспорте идут в `dispatchServerLifecycle`
(`:248-320`).

`serverIntentFor(action)` (`:352-357`, `:501-503`) отправляет имя действия как
intent, кроме Cancel, он уходит как `cancel_requested`. Получается пять
строк: `driver.order.arrive`, `driver.order.start`,
`driver.order.confirm_boarding`, `driver.order.finish` и `cancel_requested`.

Запрос: `POST {apiUrl}/api/commands/taxi/order/{orderId}` с заголовками
`Idempotency-Key: commandId` (тот же в теле) и `Authorization: Bearer`, если
токен есть. Тело `{schemaVersion:'1.0', commandId, correlationId, intent,
payload}` (`FsmTaxiCommandTransport.ts:67-112`).

`202` значит «принято» и приходит с `accepted`, `instanceId`, `status: PENDING`.
`200` бывает только на дубль по ключу идемпотентности, с `duplicate: true`.
Успехом `202` не считается, после `accepted` всегда идёт ожидание (`:274-279`).

Когда ожидание закончилось, успех публикует то же событие, что и legacy
(`:280-287`), неуспех кидает `driver.order.action.failed` и reject (`:302-319`).

## 4. Что клиент проверяет в ответах

На приёме команды (`FsmTaxiCommandTransport.ts:160-181`) требуется объект в
теле и `accepted === true`. `duplicate` должен быть boolean, `instanceId`
положительным целым, `status` и `intent` непустыми строками. `200` проходит
только при `duplicate === true`, `202` только при `duplicate === false`,
иначе `FSM_COMMAND_PROTOCOL_ERROR`. Любой не-2xx превращается в
`FSM_COMMAND_HTTP_<код>` с текстом из `detail` или `message`.

В статусе (`FsmCommandStatusTransport.ts:56-131`) `instanceId` обязан совпадать
с запрошенным и быть целым, а при `FAILED` обязателен `errorCode`.

В снапшотах отбрасываются устаревшие по `revision`, а если ревизии нет, то по
`updatedAt`. Устаревшие Query отсеиваются по `sequence`, Query, который обогнал
WS-снапшот, тоже (`realtimeEpoch`, `FsmDriverSnapshotTransport.ts:243-270`).
Сообщения WS: `{type:'snapshot'|'entity.updated', snapshot}`, `{type:'ping'}`
игнорируется, на любом другом типе соединение рвётся с
`FSM_DRIVER_REALTIME_PROTOCOL_ERROR`.

Снапшот водителя клиент ждёт такой: `{driverUserId, driver:{user, readyOrders,
activeOrders, historyOrders, currentTrip}, availableActions, updatedAt,
revision?}`, карточки с `orderId` и `state` (`:271-303`).

## 5. Ожидание результата

`DriverCommandCompletionWaiter.ts`, дедлайн по умолчанию 60 000 мс
(`DriverMapGateway.ts:112`).

Ожидание по статусу опрашивает `GET /api/commands/{instanceId}` раз в
`REACT_APP_FSM_COMMAND_STATUS_POLL_MS` (по умолчанию 1000, минимум 100,
`FsmCommandStatusTransport.ts:41-48`). `COMPLETED` успех, `FAILED` ошибка
исполнения с `errorCode`, `4xx` или невалидный ответ - терминальная
`StatusLookup`, сетевые ошибки повторяются до дедлайна (`:141-189`, `:208-211`).

Ожидание по снапшоту смотрит на состояние, а не на статус: для arrive это
`order_driver_arrived|order_in_ride|order_completed`, для start и
confirm_boarding `order_in_ride|order_completed`, для finish
`order_completed`, для cancel `order_cancelled|ride_interrupted`.
`initiallyCompleted` считает шаг выполненным, если состояние уже выше
ожидаемого (`:338-352`).

Дедлайн выходит как `Failed` с `failureKind: Timeout`.

## 6. Что сервер обязан держать

Состояние меняется только переходом графа. Иначе `No transition for {action}
from {state}` и запись в журнал ошибок, а HTTP при этом остаётся `200`: ошибка
видна через статус инстанса, не через код ответа.

Guard'ы: в `in_ride` и в терминальных состояниях отменять нельзя, стартовать
можно только из `driver_arrived`, кандидата выбирать только пока открыто
голосование.

`availableActions` считает сервер, клиент их сам не выводит. Роли проверяются
до исполнения.

## 7. Что не сходится

Клиент и граф говорят на разных именах. Клиент шлёт
`driver.order.arrive|start|finish|confirm_boarding`. Домен знает триггеры
`driver_arrived|ride_started|ride_finished` и действия
`order_arrive|order_start|order_finish` (`processes.py:78-90`). Компонента,
который переводит HTTP-intent в триггер, в присланном коде нет. Без него
команда не находит маппинг и падает на `Unsupported taxi trigger`.

`confirm_boarding` ничем не отличается от `start`. Один и тот же набор
целевых состояний, в графе просто `order_start`. При этом `boardingCode` клиент
отправляет, и в legacy он обязателен для старта (`DriverMapGateway.ts:403-416`),
а граф его не читает.

Водитель не может отменить заказ. Кнопка отмены уходит как
`cancel_requested`, а каталог ролей отдаёт этот intent пассажиру, значит
водителю прилетит `403 Role cannot execute intent cancel_requested`. Legacy
водительскую отмену умеет (`cancelDrive`, `:428-435`). Стенд принимает ещё и
`driver.order.cancel` от водителя, но это уже добавка стенда, в ТЗ такого
intent нет.

`instanceId` принимается только целым: на строковом UUID оба транспорта
падают в `FSM_COMMAND_PROTOCOL_ERROR`.

Ответ статуса без `errorCode` невалиден, клиент на этом ломается. Сервер
обязан различать «перехода нет», «guard не пропустил» и «core упал»
кодами, а не только текстом ошибки.

`TIMEOUT` и `CANCELLED` до клиента не доходят. Клиентский набор статусов
всего `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`
(`FsmCommandStatusTransport.ts:3-8`). Серверный `TIMEOUT` или `CANCELLED` он
увидит только как «долго нет терминального», сработает свой дедлайн, причина
потеряется.

Отмена из `order_in_ride` упирается в `can_cancel_order`, то есть в отказ, но
кнопка в поездке остаётся доступной. Нужно либо убирать её из
`availableActions`, либо заводить отдельный intent.

Контракт без версии и без тенанта. Путь фиксирован (`/api/commands/taxi/...`),
сервис зашит в URL, снапшоты отдают доменные имена состояний вроде
`order_in_ride`. Домен протекает в интерфейс.

Ревизия снапшота не обязательна, а нужна. `updatedAt` сравнивается как
число (`FsmDriverSnapshotTransport.ts:243-270`), строковый ISO ломает порядок,
и без числового `revision` откаты не отсеиваются.

## 8. Слабые места текущей сборки

Два независимых писателя (раздел 1): упадёт команда, и core и FSM разъедутся,
откатывать нечем.

Реализации Command API нет ни в одном присланном репозитории, только ТЗ со
статусом APPROVED.

`/drive/get` без GPS-охраны: `set_complete_state` проходит из середины поездки,
`trip-finish.spec.ts` ловит это ожиданием `c_state`, а не отказом.

Деградация тихая (раздел 2): выключенный FSM не отличить от включённого.

## 9. Нуждается в подтверждении

1. Кто переводит `driver.order.*` в триггер домена: платформа, домен или
   клиент. Сейчас не делает никто.
2. Должен ли `boardingCode` влиять на граф или остаётся атрибутом core.
3. Отмена водителем: отдельный intent или `cancel_requested` с ролью driver.
4. `instanceId` целым или строкой.
5. Нужны ли клиенту `TIMEOUT` и `CANCELLED` в статусах и кто различает
   «сервер не ответил» и «переход не случился».
6. Должен ли сервер убирать отмену из `availableActions` в `in_ride`.
7. `revision` числом и обязательным полем, иначе откаты не отсеиваются.

## 10. Что делает стенд

Стенд в `stand/` реализует разделы 3-6 на своём сервере, чтобы фронт можно было
проверять без сервера автора. `stand/graph.py` держит граф из `taxi-layer`
данными: состояния, переходы, guard'ы, каталог intent с ролями и intent'ы в том
виде, в каком их шлёт клиент. `stand/app.py` отдаёт шесть путей фронта с кодами
`202`/`200`/`403`/`422`/`401`, проверяет целый `instanceId`, требует
`errorCode` при `FAILED` и ведёт статусы `PENDING → PROCESSING →
COMPLETED|FAILED|TIMEOUT|CANCELLED`. `stand/core.py` ходит в core реальным HTTP
теми же формами, что и фронт. `stand/db.py` на SQLite хранит заказы, инстансы,
журнал переходов и журнал ошибок.

Расхождения из 7.1-7.6 и 7.9 стенд повторяет намеренно. Смоук `scripts/smoke.py` проходит 18 из 18 на заглушке ядра,
негативы проверяют, что состояние не сдвинулось.
HMAC, тенанты и арендатор упрощены.
