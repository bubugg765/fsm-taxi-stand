"""Поднять тестовый заказ на стенде: клиент + водитель в core и привязка заказа.

Запуск:  .venv/Scripts/python scripts/new_test_order.py
Печатает готовые curl-команды для сценария.

Заказ создаётся в core (b_id), поэтому команды стенда реально дёргают core.
Если нужен уже существующий заказ:  scripts/link_order.py <b_id>
"""

from __future__ import annotations

import json
import sys

import httpx

STAND = "http://127.0.0.1:8101"


def call(method: str, path: str, token: str | None = None, **kw):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = httpx.request(method, f"{STAND}{path}", headers=headers, timeout=120, **kw)
    return r.status_code, r.json()


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        b_id = int(args[0])
        _, passenger = call("POST", "/stand/user", json={"role": "passenger"})
        _, driver = call("POST", "/stand/user", json={"role": "driver"})
        _, order = call("POST", "/stand/order", json={"b_id": b_id})
        core_id = b_id
    else:
        _, passenger = call("POST", "/stand/user", json={"role": "passenger"})
        _, driver = call("POST", "/stand/user", json={"role": "driver"})
        _, order = call("POST", "/stand/order", json={"minutes": 60})
        core_id = order["coreOrderId"]

    if "orderId" not in order:
        print("не поднялся заказ:", order)
        raise SystemExit(1)

    oid, p, d = order["orderId"], passenger["token"], driver["token"]
    driver_core_id = driver.get("coreUserId")
    base = f"{STAND}/api/commands/taxi/order/{oid}"
    print(f"заказ core {core_id} -> стенд {oid}")
    print(f"клиент  {p}\nводитель {d}\n")
    steps = [
        ("клиент публикует голосование", p, {"intent": "publish_vote", "payload": {}}),
        ("клиент выбирает водителя", p, {"intent": "select_candidate", "payload": {"driverUserId": driver_core_id}}),
        ("водитель подъехал", d, {"intent": "driver.order.arrive", "payload": {}}),
        ("посадка", d, {"intent": "driver.order.start", "payload": {}}),
        ("завершение", d, {"intent": "driver.order.finish", "payload": {}}),
        ("отмена клиентом (если заказ не завершён)", p, {"intent": "cancel_requested", "payload": {"reason": "тест"}}),
    ]
    for name, tok, body in steps:
        print(f"# {name}")
        print(f'curl -s -X POST {base} -H "Authorization: Bearer {tok}" '
              f'-H "Content-Type: application/json" -d \'{json.dumps(body, ensure_ascii=False)}\'')
    print("# состояние")
    print(f'curl -s {STAND}/api/realtime/snapshot/taxi/order/{oid} -H "Authorization: Bearer {p}"')

    if "--run" in sys.argv:
        print()
        for name, tok, body in steps:
            code, res = call("POST", f"/api/commands/taxi/order/{oid}", tok, json=body)
            inst = res.get("instanceId")
            msg = ""
            for _ in range(20):
                if inst:
                    _, st = call("GET", f"/api/commands/{inst}", tok)
                    if st.get("status") in ("COMPLETED", "FAILED"):
                        msg = st["status"] + (" " + str(st.get("errorMessage")) if st.get("errorMessage") else "")
                        break
                else:
                    break
                import time as _t
                _t.sleep(0.5)
            print(f"{name}: {code} {msg or res}")
        _, snap = call("GET", f"/api/realtime/snapshot/taxi/order/{oid}", p)
        print("итог:", snap.get("state"), snap.get("availableActions"))


if __name__ == "__main__":
    main()
