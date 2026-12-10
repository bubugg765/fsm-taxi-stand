"""Taxi order graph — source of truth: fsm-ref/taxi-layer/domains/taxi/fsm_spec.py.

Copied as plain data so the stand does not depend on the MySQL stored procedure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


class A:
    PUBLISH_VOTE = "order_publish_vote"
    SELECT_CANDIDATE = "order_select_candidate"
    RELEASE_CANDIDATE = "order_release_candidate"
    CANCEL = "order_cancel_by_client"
    ARRIVE = "order_arrive"
    START = "order_start"
    FINISH = "order_finish"
    ASSIGN_DIRECT = "order_assign_direct"
    PUBLISH_OFFER = "order_publish_offer"
    SELECT_OFFER = "order_select_offer"
    EXPIRE = "order_expire"
    INTERRUPT_RIDE = "order_interrupt_ride"
    NO_SHOW = "order_no_show"


class S:
    CREATED = "order_created"
    VOTE_WAITING = "order_vote_waiting_candidates"
    VOTE_ASSIGNED = "order_vote_driver_assigned"
    VOTE_NO_SHOW = "order_vote_no_show"
    DRIVER_ASSIGNED = "order_driver_assigned"
    DRIVER_ARRIVED = "order_driver_arrived"
    IN_RIDE = "order_in_ride"
    COMPLETED = "order_completed"
    CANCELLED = "order_cancelled"
    EXPIRED = "order_expired"
    INTERRUPTED = "ride_interrupted"
    OFFER_WAITING = "order_offer_waiting"


TERMINAL = {S.COMPLETED, S.CANCELLED, S.EXPIRED, S.INTERRUPTED, S.VOTE_NO_SHOW}


@dataclass(frozen=True)
class Tr:
    action: str
    from_state: str
    to_state: str
    guard: Optional[str] = None


TRANSITIONS: Tuple[Tr, ...] = (
    Tr(A.PUBLISH_VOTE, S.CREATED, S.VOTE_WAITING),
    Tr(A.SELECT_CANDIDATE, S.VOTE_WAITING, S.VOTE_ASSIGNED, "can_select_candidate"),
    Tr(A.RELEASE_CANDIDATE, S.VOTE_ASSIGNED, S.VOTE_WAITING),
    Tr(A.NO_SHOW, S.VOTE_ASSIGNED, S.VOTE_NO_SHOW),
    Tr(A.ASSIGN_DIRECT, S.CREATED, S.DRIVER_ASSIGNED),
    Tr(A.PUBLISH_OFFER, S.CREATED, S.OFFER_WAITING),
    Tr(A.SELECT_OFFER, S.OFFER_WAITING, S.DRIVER_ASSIGNED),
    Tr(A.ARRIVE, S.VOTE_ASSIGNED, S.DRIVER_ARRIVED),
    Tr(A.ARRIVE, S.DRIVER_ASSIGNED, S.DRIVER_ARRIVED),
    Tr(A.START, S.DRIVER_ARRIVED, S.IN_RIDE, "can_start_ride"),
    Tr(A.FINISH, S.IN_RIDE, S.COMPLETED),
    Tr(A.CANCEL, S.CREATED, S.CANCELLED, "can_cancel_order"),
    Tr(A.CANCEL, S.VOTE_WAITING, S.CANCELLED, "can_cancel_order"),
    Tr(A.CANCEL, S.VOTE_ASSIGNED, S.CANCELLED, "can_cancel_order"),
    Tr(A.CANCEL, S.DRIVER_ASSIGNED, S.CANCELLED, "can_cancel_order"),
    Tr(A.CANCEL, S.DRIVER_ARRIVED, S.CANCELLED, "can_cancel_order"),
    Tr(A.CANCEL, S.OFFER_WAITING, S.CANCELLED, "can_cancel_order"),
    Tr(A.EXPIRE, S.CREATED, S.EXPIRED),
    Tr(A.EXPIRE, S.VOTE_WAITING, S.EXPIRED),
    Tr(A.EXPIRE, S.OFFER_WAITING, S.EXPIRED),
    Tr(A.INTERRUPT_RIDE, S.IN_RIDE, S.INTERRUPTED),
)

# Intent — ровно те строки, что отправляет фронт (`DriverMapGateway.serverIntentFor`):
# lifecycle-действия уходят под собственным именем, Cancel — как `cancel_requested`.
# Водительская отмена ролью запрещена (403), у пассажира `cancel_requested` — своя.
INTENTS: Dict[str, Dict[str, object]] = {
    "driver.order.arrive": {"action": A.ARRIVE, "role": "driver", "payload": ()},
    "driver.order.start": {"action": A.START, "role": "driver", "payload": ()},
    "driver.order.confirm_boarding": {"action": A.START, "role": "driver", "payload": ("boardingCode",)},
    "driver.order.finish": {"action": A.FINISH, "role": "driver", "payload": ()},
    "cancel_requested": {"action": A.CANCEL, "role": "passenger", "payload": ("reason",)},
    "driver.order.cancel": {"action": A.CANCEL, "role": "driver", "payload": ("reason",)},
    "publish_vote": {"action": A.PUBLISH_VOTE, "role": "passenger", "payload": ()},
    "select_candidate": {"action": A.SELECT_CANDIDATE, "role": "passenger", "payload": ("driverUserId",)},
    "publish_offer": {"action": A.PUBLISH_OFFER, "role": "passenger", "payload": ()},
}


def find(action: str, state: str) -> Optional[Tr]:
    for tr in TRANSITIONS:
        if tr.action == action and tr.from_state == state:
            return tr
    return None


def available_actions(state: str) -> List[str]:
    mapping = {
        A.CANCEL: "cancel",
        A.SELECT_CANDIDATE: "selectCandidate",
        A.RELEASE_CANDIDATE: "releaseCandidate",
        A.SELECT_OFFER: "selectOffer",
        A.START: "confirmBoarding",
        A.ARRIVE: "arrive",
        A.FINISH: "finish",
    }
    out: List[str] = []
    for tr in TRANSITIONS:
        if tr.from_state != state:
            continue
        name = mapping.get(tr.action)
        if name and name not in out:
            out.append(name)
    return out


def guard(name: str, state: str) -> Optional[str]:
    """Return rejection reason or None."""
    if name == "can_cancel_order":
        if state == S.IN_RIDE:
            return "Cannot cancel an order after ride start"
        if state in TERMINAL:
            return "Cannot cancel terminal order"
        return None
    if name == "can_start_ride":
        if state != S.DRIVER_ARRIVED:
            return "Ride can start only after driver arrival"
        return None
    if name == "can_select_candidate":
        if state != S.VOTE_WAITING:
            return "Candidate can be selected only while vote is open"
        return None
    return None
