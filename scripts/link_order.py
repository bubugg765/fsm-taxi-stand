"""Привязать заказ core к стенду и напечатать готовые curl-команды.

Использование:  .venv/Scripts/python scripts/link_order.py <b_id>

b_id берётся на форме теста API: https://ibronevik.ru/taxi/c/0/drive
(создание заказа, из ответа поле b_id).
"""

from __future__ import annotations

import sys

import httpx

STAND = "http://127.0.0.1:8101"


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    b_id = int(sys.argv[1])

    passenger = httpx.post(f"{STAND}/stand/user", json={"role": "passenger"}).json()
    driver = httpx.post(f"{STAND}/stand/user", json={"role": "driver"}).json()
    order = httpx.post(f"{STAND}/stand/order", json={"b_id": b_id}).json()
    order_id = order["orderId"]

    p, d = passenger["token"], driver["token"]
    print(f"заказ core {b_id} -> заказ стенда {order_id}")
    print(f"пассажир {p}\nводитель  {d}\n")
    print("# отмена пассажиром:")
    print(
        f'curl -X POST {STAND}/api/commands/taxi/order/{order_id} '
        f'-H "Authorization: Bearer {p}" -H "Content-Type: application/json" '
        f'-d \'{{"intent":"cancel_requested","payload":{{"reason":"тест"}}}}\''
    )
    print("# состояние:")
    print(f'curl {STAND}/api/realtime/snapshot/taxi/order/{order_id} -H "Authorization: Bearer {p}"')


if __name__ == "__main__":
    main()
