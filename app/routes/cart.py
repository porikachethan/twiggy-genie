from typing import Any

from fastapi import APIRouter

from app.routes.deps import DbSession, UserId
from app.schemas import CartAdd, CartUpdate
from app.services import carts

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("")
def view(user_id: UserId, session: DbSession) -> dict[str, Any]:
    return carts.view_cart(session, user_id)


@router.post("/items")
def add(body: CartAdd, user_id: UserId, session: DbSession) -> dict[str, Any]:
    return carts.add_item(session, user_id, body.dish_id, body.quantity)


@router.patch("/items/{dish_id}")
def update(dish_id: str, body: CartUpdate, user_id: UserId, session: DbSession) -> dict[str, Any]:
    return carts.update_item(session, user_id, dish_id, body.quantity)


@router.delete("/items/{dish_id}")
def remove(dish_id: str, user_id: UserId, session: DbSession) -> dict[str, Any]:
    return carts.remove_item(session, user_id, dish_id)
