"""HTTP-обёртка над legacy Core API (ibronevik).

Формы запросов взяты из fsm-react/adapter/core_adapter.py и src/API/order.ts:
все действия — POST {CORE_API_URL}/drive/get/{b_id}, form-encoded, action=set_*_state.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

import requests

CORE_API_URL = os.environ.get("CORE_API_URL", "https://ibronevik.ru/taxi/c/0").rstrip("/")
CORE_TIMEOUT = float(os.environ.get("CORE_TIMEOUT", "15"))


class CoreError(RuntimeError):
    pass


def _post(path: str, form: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{CORE_API_URL}{path}"
    resp = requests.post(url, data=form, timeout=CORE_TIMEOUT)
    try:
        body = resp.json()
    except ValueError as exc:
        raise CoreError(f"{resp.status_code} non-JSON from {path}: {resp.text[:200]}") from exc
    if body.get("status") == "error":
        raise CoreError(str(body.get("message") or body))
    if resp.status_code >= 500:
        raise CoreError(f"{resp.status_code} from {path}")
    return body


def drive_action(b_id: int, form: Dict[str, Any]) -> Dict[str, Any]:
    return _post(f"/drive/get/{b_id}", form)


def create_order(form: Dict[str, Any]) -> Dict[str, Any]:
    return _post("/drive", form)


def set_arrive_state(b_id: int, token: str, u_hash: str) -> Dict[str, Any]:
    return drive_action(b_id, {"action": "set_arrive_state", "token": token, "u_hash": u_hash})


def set_start_state(b_id: int, token: str, u_hash: str, boarding_code: Optional[str] = None) -> Dict[str, Any]:
    form: Dict[str, Any] = {"action": "set_start_state", "token": token, "u_hash": u_hash}
    if boarding_code not in (None, ""):
        form["b_driver_code"] = boarding_code
    return drive_action(b_id, form)


def set_complete_state(b_id: int, token: str, u_hash: str) -> Dict[str, Any]:
    return drive_action(b_id, {"action": "set_complete_state", "token": token, "u_hash": u_hash})


def set_cancel_state(b_id: int, token: str, u_hash: str, reason: Optional[str] = None) -> Dict[str, Any]:
    form: Dict[str, Any] = {"action": "set_cancel_state", "token": token, "u_hash": u_hash}
    if reason:
        form["reason"] = reason
    return drive_action(b_id, form)


def set_performer(b_id: int, token: str, u_hash: str, driver_core_u_id: int) -> Dict[str, Any]:
    return drive_action(
        b_id,
        {
            "action": "set_performer",
            "u_id": driver_core_u_id,
            "performer": 1,
            "token": token,
            "u_hash": u_hash,
            "data": json.dumps({"c_payment_way": 2}),
        },
    )
