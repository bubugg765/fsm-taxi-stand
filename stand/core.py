"""HTTP-обёртка над legacy Core API (ibronevik).

Формы запросов взяты из fsm-react/adapter/core_adapter.py и src/API/order.ts:
все действия — POST {CORE_API_URL}/drive/get/{b_id}, form-encoded, action=set_*_state.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

import uuid

import requests

CORE_API_URL = os.environ.get("CORE_API_URL", "https://ibronevik.ru/taxi/c/0").rstrip("/")
API_URL = f"{CORE_API_URL}/api/v1"
CORE_TIMEOUT = float(os.environ.get("CORE_TIMEOUT", "15"))


class CoreError(RuntimeError):
    pass


def _post(path: str, form: Dict[str, Any]) -> Dict[str, Any]:
    # core отдаёт JSON только с завершающим слешем, иначе 302 на HTML-страницу
    url = f"{CORE_API_URL}{path}"
    if not url.endswith("/"):
        url += "/"
    print("CORE POST", url, flush=True)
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
    return _post(f"/api/v1/drive/{b_id}", form)


def register_user(role: int | str = 1) -> Dict[str, Any]:
    """Зарегистрировать пользователя в core и вернуть токен/u_hash."""
    role = {"passenger": 1, "client": 1, "driver": 2}.get(str(role), role)
    role = int(role)
    phone = f"+79{uuid.uuid4().int % 10**9:09d}"
    body = _post("/api/v1/register/", {
        "u_name": f"stand{role}", "u_phone": phone,
        "password": str(uuid.uuid4())[:12], "u_role": str(role), "st": "1",
    })
    data = body.get("data") or {}
    if not data.get("token"):
        raise CoreError(f"core не вернул токен: {body}")
    return {"u_id": int(data["u_id"]), "token": data["token"], "u_hash": data["u_hash"], "phone": phone}


def create_order(form: Dict[str, Any], *, token: str, u_hash: str, u_id: int) -> Dict[str, Any]:
    """Создать заказ в core. form — поля b_*; дата приходит уже в формате core."""
    body = dict(form)
    body.setdefault("b_payment_way", "1")
    return _post("/api/v1/drive", {
        "token": token, "u_hash": u_hash, "u_id": str(u_id), "data": json.dumps(body, ensure_ascii=False),
    })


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
