from typing import Any

from fastapi import APIRouter

from app.routes.deps import DbSession, UserId
from app.schemas import PlaceOrder
from app.services import orders

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview")
def preview(user_id: UserId, session: DbSession) -> dict[str, Any]:
    return orders.preview_order(session, user_id)


@router.post("", status_code=201)
def place(body: PlaceOrder, user_id: UserId, session: DbSession) -> dict[str, Any]:
    return orders.place_order(session, user_id, body.confirmation_id)
