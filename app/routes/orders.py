import asyncio
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.db import in_session
from app.routes.deps import DbSession, UserId
from app.schemas import PlaceOrder
from app.services import orders
from app.sse import format_event, sse_response

router = APIRouter(prefix="/api/orders", tags=["orders"])

POLL_SECONDS = 2


@router.post("/preview")
def preview(user_id: UserId, session: DbSession) -> dict[str, Any]:
    return orders.preview_order(session, user_id)


@router.post("", status_code=201)
def place(body: PlaceOrder, user_id: UserId, session: DbSession) -> dict[str, Any]:
    return orders.place_order(session, user_id, body.confirmation_id)


@router.get("/{order_id}/events")
def events(order_id: int, user_id: UserId, session: DbSession) -> StreamingResponse:
    """Stream a status event now and at each change, until delivered or cancelled."""
    order = orders.get_order(session, user_id, order_id)
    return sse_response(_status_changes(user_id, order))


async def _status_changes(user_id: int, order: dict[str, Any]) -> AsyncIterator[str]:
    sent = None
    while True:
        if order["status"] != sent:
            sent = order["status"]
            yield format_event("status", {"order_id": order["id"], "status": sent})
        if sent in orders.FINAL:
            return
        await asyncio.sleep(POLL_SECONDS)
        order = await in_session(orders.get_order, user_id, order["id"])
