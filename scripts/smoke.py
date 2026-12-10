"""Smoke: полный проход по графу и негативы, без сети (core замокан)."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["STAND_DB"] = os.path.join(tempfile.mkdtemp(), "smoke.db")

from fastapi.testclient import TestClient  # noqa: E402

from stand import core  # noqa: E402
from stand.app import app  # noqa: E402

CALLS: list[str] = []


def _ok(*a, **k):
    CALLS.append("ok")
    return {"status": "success", "data": {}}


for fn in ("set_arrive_state", "set_start_state", "set_complete_state", "set_cancel_state", "drive_action"):
    setattr(core, fn, _ok)
core.set_performer = _ok


client = TestClient(app)
cl = client.__enter__()


def user(role: str) -> str:
    r = cl.post("/stand/user", json={"role": role}).json()
    return r["token"]


DRIVER = user("driver")
PASSENGER = user("passenger")
H = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731


def new_order() -> int:
    with __import__("stand.db", fromlist=["db"]).connect() as conn:
        return __import__("stand.db", fromlist=["db"]).create_order(conn, core_order_id=555, b_state=1)


def cmd(order_id: int, intent: str, token: str, payload=None, key=None):
    headers = {**H(token)}
    cid = key or f"cmd-{uuid.uuid4()}"
    if key:
        headers["Idempotency-Key"] = key
    body = {"schemaVersion": "1.0", "commandId": cid, "correlationId": "corr", "intent": intent, "payload": payload or {}}
    return cl.post(f"/api/commands/taxi/order/{order_id}", json=body, headers=headers)


def wait(instance_id: str, token: str = DRIVER) -> str:
    for _ in range(200):
        st = cl.get(f"/api/commands/{instance_id}", headers=H(token)).json()["status"]
        if st not in ("PENDING", "PROCESSING"):
            return st
        time.sleep(0.02)
    return "TIMEOUT"


def state(order_id: int) -> str:
    return cl.get(f"/api/realtime/snapshot/taxi/order/{order_id}", headers=H(DRIVER)).json()["state"]


fails = []


def check(name: str, cond: bool) -> None:
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def run(order_id: int, intent: str, token: str, payload=None, key=None, expect_status=None) -> str:
    r = cmd(order_id, intent, token, payload, key)
    assert r.status_code in (200, 202), r.text
    st = wait(r.json()["instanceId"])
    if st == "FAILED":
        print("   error:", cl.get(f"/api/commands/{r.json()['instanceId']}", headers=H(token)).json().get("errorCode"), "| order", order_id, "| state", state(order_id))
    if expect_status:
        check(f"{intent}: status {expect_status}", st == expect_status)
    return st


o = new_order()
check("создание: 202", cmd(o, "driver.order.arrive", DRIVER).status_code == 202)
o = new_order()

check("роль: пассажир не жмёт driver.order.arrive", cmd(o, "driver.order.arrive", PASSENGER).status_code == 403)
check("чужой intent: 422", cmd(o, "нет_такого", DRIVER).status_code == 422)
check("без токена: 401", cl.post("/api/commands/taxi/order/1", json={"intent": "driver.order.finish"}).status_code == 401)

run(o, "publish_vote", PASSENGER)
check("состояние после publish_vote", state(o) == "order_vote_waiting_candidates")
run(o, "select_candidate", PASSENGER, {"driverUserId": 7})
check("состояние после select_candidate", state(o) == "order_vote_driver_assigned")

i = cmd(o, "driver.order.arrive", DRIVER, key="dup-1").json()
r2 = cmd(o, "driver.order.arrive", DRIVER, key="dup-1")
check("дубль: 200/duplicate", r2.status_code == 200 and r2.json()["duplicate"] is True)
check("дубль: тот же instanceId", r2.json()["instanceId"] == i["instanceId"])

run(o, "driver.order.arrive", DRIVER)
check("состояние после arrive", state(o) == "order_driver_arrived")
run(o, "driver.order.confirm_boarding", DRIVER, {"boardingCode": "3"})
check("состояние после start", state(o) == "order_in_ride")

check("негатив: отмена в поездке", run(o, "cancel_requested", PASSENGER, {"reason": "x"}) == "FAILED")
check("состояние не сдвинулось", state(o) == "order_in_ride")

run(o, "driver.order.finish", DRIVER)
check("состояние после finish", state(o) == "order_completed")

o2 = new_order()
def failed_with_code(order_id: int, intent: str) -> tuple[str, str | None]:
    r = cmd(order_id, intent, DRIVER)
    st = wait(r.json()["instanceId"])
    code = cl.get(f"/api/commands/{r.json()['instanceId']}", headers=H(DRIVER)).json().get("errorCode")
    return st, code


check("негатив: finish из order_created", failed_with_code(o2, "driver.order.finish")[0] == "FAILED")
check("FAILED несёт errorCode", bool(failed_with_code(o2, "driver.order.finish")[1]))
check("негатив: start без arrive", run(o2, "driver.order.confirm_boarding", DRIVER) == "FAILED")
run(o2, "cancel_requested", PASSENGER, {"reason": "передумал"})
check("отмена из order_created", state(o2) == "order_cancelled")

snap = cl.get(f"/api/realtime/snapshot/taxi/order/{o}", headers=H(DRIVER)).json()
check("availableActions в терминале пусты", snap["availableActions"] == [])

cl.__exit__(None, None, None)
print(f"\nвызовов core: {len(CALLS)}, провалов: {len(fails)}")
sys.exit(1 if fails else 0)
