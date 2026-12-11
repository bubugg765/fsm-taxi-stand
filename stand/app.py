"""Стенд Command API такси поверх графа taxi-layer.

Реализует ровно те пути и коды, которые зовёт фронт:
  POST /api/commands/taxi/order/{id}     202 ново / 200 дубль / 403 роль / 422 intent
  GET  /api/commands/{instanceId}        PENDING|PROCESSING|COMPLETED|FAILED|TIMEOUT|CANCELLED
  GET  /api/realtime/snapshot/taxi/order/{id}
  GET  /api/realtime/snapshot/taxi/driver/{userId}

Это стенд, а не сервер заказчика: одна SQLite, без HMAC-платформы и тенантов.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import BackgroundTasks, Body, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from . import core, db, graph

COMMAND_TIMEOUT = float(os.environ.get("COMMAND_TIMEOUT_S", "30"))

app = FastAPI(title="taxi fsm stand", version="0.1.0")


@app.on_event("startup")
def _startup() -> None:
    db.init()


# ---------------------------------------------------------------- auth

def _auth(authorization: Optional[str]) -> Dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, {"code": "FSM_UNAUTHORIZED"})
    token = authorization.split(" ", 1)[1].strip()
    with db.connect() as conn:
        row = db.user_by_token(conn, token)
    if row is None:
        raise HTTPException(401, {"code": "FSM_UNAUTHORIZED"})
    return {"id": row["id"], "role": row["role"], "core_u_id": row["core_u_id"], "token": row["token"], "u_hash": row["u_hash"]}


# ---------------------------------------------------------------- execution

def _execute(instance_id: int, intent: str, action: str, order_id: int, actor: Dict[str, Any], payload: Dict[str, Any]) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE commands SET status='PROCESSING', updated_at=? WHERE instance_id=?", (db.now(), instance_id))
        order = db.get_order(conn, order_id)
        if order is None:
            conn.execute("UPDATE commands SET status='FAILED', error='order not found', error_code='FSM_ORDER_NOT_FOUND', updated_at=? WHERE instance_id=?", (db.now(), instance_id))
            return
        if order["core_order_id"] is None:
            conn.execute("UPDATE commands SET status='FAILED', error='order has no core mapping', error_code='FSM_ORDER_NO_CORE_MAPPING', updated_at=? WHERE instance_id=?", (db.now(), instance_id))
            return
        state = order["state"]
        tr = graph.find(action, state)
        if tr is None:
            reason = f"No transition for {action} from {state}"
            code = "FSM_COMMAND_NO_TRANSITION"
            db.log_error(conn, order_id=order_id, action=action, reason=reason, user_id=actor["id"])
            conn.execute("UPDATE commands SET status='FAILED', error=?, error_code=?, updated_at=? WHERE instance_id=?", (reason, code, db.now(), instance_id))
            return
        if tr.guard:
            reason = graph.guard(tr.guard, state)
            if reason:
                code = "FSM_COMMAND_GUARD_REJECTED"
                db.log_error(conn, order_id=order_id, action=action, reason=reason, user_id=actor["id"])
                conn.execute("UPDATE commands SET status='FAILED', error=?, error_code=?, updated_at=? WHERE instance_id=?", (reason, code, db.now(), instance_id))
                return

    b_id = order["core_order_id"]
    token, u_hash = actor["token"], actor["u_hash"] or ""
    try:
        if action == graph.A.ARRIVE:
            core.set_arrive_state(b_id, token, u_hash)
        elif action == graph.A.START:
            core.set_start_state(b_id, token, u_hash, payload.get("boardingCode"))
        elif action == graph.A.FINISH:
            core.set_complete_state(b_id, token, u_hash)
        elif action == graph.A.CANCEL:
            core.set_cancel_state(b_id, token, u_hash, payload.get("reason"))
        elif action == graph.A.PUBLISH_VOTE:
            core.drive_action(b_id, {"action": "set_confirm_state", "token": token, "u_hash": u_hash})
        elif action == graph.A.SELECT_CANDIDATE:
            core.set_performer(b_id, token, u_hash, int(payload["driverUserId"]))
        elif action == graph.A.PUBLISH_OFFER:
            pass
        else:
            raise core.CoreError(f"unmapped action {action}")
    except core.CoreError as exc:
        with db.connect() as conn:
            db.log_error(conn, order_id=order_id, action=action, reason=str(exc), user_id=actor["id"])
            code = "FSM_COMMAND_CORE_ERROR"
            conn.execute("UPDATE commands SET status='FAILED', error=?, error_code=?, updated_at=? WHERE instance_id=?", (str(exc), code, db.now(), instance_id))
        return

    with db.connect() as conn:
        db.set_order_state(conn, order_id, action=action, from_state=tr.from_state, to_state=tr.to_state, user_id=actor["id"])
        conn.execute("UPDATE commands SET status='COMPLETED', updated_at=? WHERE instance_id=?", (db.now(), instance_id))


# ---------------------------------------------------------------- command api

@app.post("/api/commands/taxi/order/{order_id}")
def post_command(
    order_id: int,
    background: BackgroundTasks,
    body: Dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
    idempotency_key: Optional[str] = Header(None),
) -> JSONResponse:
    actor = _auth(authorization)
    intent = body.get("intent") or ""
    spec = graph.INTENTS.get(intent)
    if spec is None:
        raise HTTPException(422, {"code": "FSM_COMMAND_PROTOCOL_ERROR", "intent": intent})
    if spec["role"] != actor["role"]:
        raise HTTPException(403, {"code": "FSM_COMMAND_FORBIDDEN", "message": f"Role cannot execute intent {intent}"})

    command_id = idempotency_key or body.get("commandId") or f"cmd-{uuid.uuid4()}"
    payload = body.get("payload") or {}

    with db.connect() as conn:
        existing = conn.execute("SELECT * FROM commands WHERE command_id=?", (command_id,)).fetchone()
        if existing is not None:
            return JSONResponse(
                status_code=200,
                content={"accepted": False, "duplicate": True, "instanceId": existing["instance_id"],
                         "status": existing["status"], "intent": existing["intent"]},
            )
        instance_id = db.new_instance_id(conn)
        conn.execute(
            """INSERT INTO commands (command_id, instance_id, intent, order_id, actor_user_id, actor_role, status, payload_json)
               VALUES (?,?,?,?,?,?,?,?)""",
            (command_id, instance_id, intent, order_id, actor["id"], actor["role"], "PENDING", json.dumps(payload)),
        )

    background.add_task(_execute, instance_id, intent, str(spec["action"]), order_id, actor, payload)
    return JSONResponse(
        status_code=202,
        content={"accepted": True, "duplicate": False, "instanceId": instance_id, "status": "PENDING", "intent": intent},
    )


@app.get("/api/commands/{instance_id}")
def get_command(instance_id: int, authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    _auth(authorization)
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM commands WHERE instance_id=?", (instance_id,)).fetchone()
    if row is None:
        raise HTTPException(404, {"code": "FSM_INSTANCE_NOT_FOUND"})
    return {
        "instanceId": row["instance_id"],
        "intent": row["intent"],
        "status": row["status"],
        "errorCode": row["error_code"],
        "errorMessage": row["error"],
    }


# ---------------------------------------------------------------- snapshots

def _snapshot(conn, order) -> Dict[str, Any]:
    return {
        "schemaVersion": "1.0",
        "orderId": order["id"],
        "coreOrderId": order["core_order_id"],
        "state": order["state"],
        "bState": order["b_state"],
        "cState": order["c_state"],
        "availableActions": graph.available_actions(order["state"]),
        "updatedAt": order["updated_at"],
    }


@app.get("/api/realtime/snapshot/taxi/order/{order_id}")
def snapshot_order(order_id: int, authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    _auth(authorization)
    with db.connect() as conn:
        order = db.get_order(conn, order_id)
        if order is None:
            raise HTTPException(404, {"code": "FSM_ORDER_NOT_FOUND"})
        return _snapshot(conn, order)


@app.get("/api/realtime/snapshot/taxi/driver/{user_id}")
def snapshot_driver(user_id: int, authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    actor = _auth(authorization)
    del user_id
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE state NOT IN ('order_completed','order_cancelled','order_expired','ride_interrupted')"
        ).fetchall()
        cards = [
            {"orderId": r["id"], "state": r["state"], "coreOrderId": r["core_order_id"],
             "updatedAt": r["updated_at"]}
            for r in rows
        ]
        active = [c for c in cards if c["state"] in (graph.S.IN_RIDE, graph.S.DRIVER_ARRIVED)]
        ready = [c for c in cards if c not in active]
        return {
            "schemaVersion": "1.0",
            "driverUserId": str(actor["id"]),
            "driver": {
                "user": {"id": actor["id"], "role": actor["role"]},
                "readyOrders": ready,
                "activeOrders": active,
                "historyOrders": [],
                "currentTrip": active[0] if active else None,
            },
            "availableActions": sorted({a for c in cards for a in graph.available_actions(c["state"])}),
            "updatedAt": db.now(),
        }


# ---------------------------------------------------------------- helpers for the stand

@app.post("/stand/order")
def create_order(payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Привязать заказ core (`b_id`) или создать новый заказ в core и привязать.

    Новый заказ: {"minutes": 60} — через сколько минут подача; адреса по умолчанию.
    """
    body: Dict[str, Any] = {}
    core_order_id = payload.get("b_id")
    if not core_order_id:
        client = core.register_user(1)
        with db.connect() as conn:
            db.upsert_user(conn, role="passenger", phone=client["phone"],
                           core_u_id=client["u_id"], token=client["token"],
                           u_hash=client["u_hash"])
            client_id = conn.execute("SELECT id FROM users WHERE phone=?", (client["phone"],)).fetchone()[0]
        form = dict(payload.get("form") or {})
        form.setdefault("b_start_address", payload.get("start") or "Тест, старт")
        form.setdefault("b_start_latitude", "55.75")
        form.setdefault("b_start_longitude", "37.61")
        form.setdefault("b_destination_address", payload.get("dest") or "Тест, финиш")
        if not form.get("b_start_datetime"):
            tz = timezone(timedelta(hours=3))
            when = datetime.now(tz) + timedelta(minutes=int(payload.get("minutes") or 60))
            form["b_start_datetime"] = when.strftime("%Y-%m-%d %H:%M:%S+03:00")
        body = core.create_order(form, token=client["token"], u_hash=client["u_hash"], u_id=client["u_id"])
        core_order_id = (body.get("data") or {}).get("b_id")
        if not core_order_id:
            raise HTTPException(502, {"message": f"core не создал заказ: {body}"})
    with db.connect() as conn:
        order_id = db.create_order(conn, core_order_id=int(core_order_id), b_state=None)
    return {"orderId": order_id, "coreOrderId": int(core_order_id), "clientId": locals().get("client_id"), "core": body}


@app.post("/stand/user")
def create_user(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """Зарегистрировать локального пользователя стенда (роль + токен)."""
    role = payload.get("role", "driver")
    if not payload.get("local"):
        core_user = core.register_user(2 if role == "driver" else 1)
        with db.connect() as conn:
            db.upsert_user(conn, role=role, phone=core_user["phone"], core_u_id=core_user["u_id"],
                           token=core_user["token"], u_hash=core_user["u_hash"])
        return {"role": role, "phone": core_user["phone"], "token": core_user["token"],
                "coreUserId": core_user["u_id"]}
    phone = payload.get("phone") or f"+79{uuid.uuid4().int % 10**9:09d}"
    core_u_id = payload.get("coreUserId")
    token = payload.get("token") or f"tok-{uuid.uuid4()}"
    u_hash = payload.get("uHash") or ""
    with db.connect() as conn:
        db.upsert_user(conn, role=role, phone=phone, core_u_id=core_u_id or 0, token=token, u_hash=u_hash)
    return {"role": role, "phone": phone, "token": token}


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.exception_handler(HTTPException)
async def http_exc(_: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=detail)
