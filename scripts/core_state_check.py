"""Полный цикл с проверкой состояния в core после каждого шага.

Печатает b_state, прочитанный из core (POST /api/v1/drive/now водителем),
рядом с состоянием стенда. Нужен, чтобы доказать, что меняется именно core.
"""
from __future__ import annotations

import sqlite3
import sys
import time

import requests

STAND = "http://127.0.0.1:8101"
CORE = "https://ibronevik.ru/taxi/c/0"


def call(method: str, path: str, token: str, json=None):
    r = requests.request(method, STAND + path, headers={"Authorization": f"Bearer {token}"}, json=json, timeout=60)
    return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {})


def core_state(driver: dict, b_id: int) -> dict:
    j = requests.post(
        f"{CORE}/api/v1/drive/get/{b_id}",
        data={"token": driver["token"], "u_hash": driver["u_hash"], "u_id": driver["core_u_id"]},
        timeout=30,
    ).json()
    b = (j.get("data") or {}).get("booking", {}).get(str(b_id)) or {}
    return {k: b.get(k) for k in ("b_state", "b_confirm_state", "c_state", "b_driver_code", "b_performer")}


def main() -> int:
    import subprocess

    out = subprocess.run([sys.executable, "scripts/new_test_order.py"], capture_output=True, text=True, encoding="utf-8").stdout
    oid = int([l for l in out.splitlines() if "стенд" in l][0].split("стенд")[1].strip())
    p_token = [l for l in out.splitlines() if l.startswith("клиент")][0].split()[1]
    d_token = [l for l in out.splitlines() if l.startswith("водитель")][0].split()[1]

    db = sqlite3.connect("stand.db")
    b_id = db.execute("select core_order_id from orders where id=?", (oid,)).fetchone()[0]
    driver = dict(
        zip(
            ("token", "u_hash", "core_u_id"),
            db.execute("select token, u_hash, core_u_id from users where token=?", (d_token,)).fetchone(),
        )
    )
    driver_core_id = driver["core_u_id"]
    print(f"заказ стенда {oid} = core {b_id}")

    steps = [
        ("клиент публикует голосование", p_token, {"intent": "publish_vote", "payload": {}}),
        ("клиент выбирает водителя", p_token, {"intent": "select_candidate", "payload": {"driverUserId": driver_core_id}}),
        ("водитель подъехал", d_token, {"intent": "driver.order.arrive", "payload": {}}),
        ("посадка", d_token, {"intent": "driver.order.start", "payload": {}}),
        ("завершение", d_token, {"intent": "driver.order.finish", "payload": {}}),
    ]
    ok = True
    for name, tok, body in steps:
        before = core_state(driver, b_id)
        code, res = call("POST", f"/api/commands/taxi/order/{oid}", tok, json=body)
        inst = res.get("instanceId")
        status = ""
        for _ in range(30):
            _, st = call("GET", f"/api/commands/{inst}", tok)
            if st.get("status") in ("COMPLETED", "FAILED"):
                status = st["status"] + (" " + str(st.get("errorMessage")) if st.get("errorMessage") else "")
                break
            time.sleep(0.5)
        time.sleep(1)
        after = core_state(driver, b_id)
        _, snap = call("GET", f"/api/realtime/snapshot/taxi/order/{oid}", p_token)
        good = status.startswith("COMPLETED")
        ok = ok and good
        print(f"{name}: {status} | core {before} -> {after} | стенд {snap.get('state')}")
        if not good:
            break
    print("ИТОГ:", "ok" if ok else "провал")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
