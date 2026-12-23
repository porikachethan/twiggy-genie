"""Orders and the delivery simulator.

An order's status is never stored. It is worked out from when the order was
placed, so it needs no background job and survives restarts.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Order, OrderItem, Restaurant
from app.services.carts import cart_lines, empty_cart, ensure_open, lock_cart
from app.services.errors import Conflict, InvalidRequest, NotFound
from app.services.users import get_user

STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLED = "CANCELLED"
CANCELLABLE = ("PLACED", "ACCEPTED")


def order_status(order: Order, now: datetime | None = None) -> str:
    if order.cancelled_at is not None:
        return CANCELLED
    elapsed = ((now or datetime.now(UTC)) - order.placed_at).total_seconds()
    steps = int(max(elapsed, 0) // get_settings().sim_step_seconds)
    return STAGES[min(steps, len(STAGES) - 1)]


def _order(order: Order) -> dict[str, Any]:
    return {
        "id": order.id,
        "status": order_status(order),
        "restaurant": {"id": order.restaurant_id, "name": order.restaurant_name},
        "items": [
            {
                "dish_id": item.dish_id,
                "name": item.name,
                "price": item.price,
                "quantity": item.quantity,
                "line_total": item.price * item.quantity,
            }
            for item in order.items
        ],
        "total": order.total,
        "address": order.address,
        "lat": order.lat,
        "lng": order.lng,
        "placed_at": order.placed_at.isoformat(),
        "cancelled_at": order.cancelled_at and order.cancelled_at.isoformat(),
    }


def create_order(session: Session, user_id: int) -> dict[str, Any]:
    """Place an order for everything in the user's cart, then empty the cart."""
    user = get_user(session, user_id)
    cart = lock_cart(session, user_id)
    lines = cart_lines(session, user_id)
    if not lines or cart.restaurant_id is None:
        raise InvalidRequest("cart_empty", "Your cart is empty.")
    restaurant = session.get_one(Restaurant, cart.restaurant_id, populate_existing=True)
    ensure_open(restaurant)

    order = Order(
        user_id=user_id,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        total=sum(dish.price * item.quantity for item, dish in lines),
        address=user.address,
        lat=user.lat,
        lng=user.lng,
        placed_at=datetime.now(UTC),
        items=[
            OrderItem(dish_id=dish.id, name=dish.name, price=dish.price, quantity=item.quantity)
            for item, dish in lines
        ],
    )
    session.add(order)
    empty_cart(session, cart)
    session.commit()
    return _order(order)


def _find_order(session: Session, user_id: int, order_id: int, *, lock: bool = False) -> Order:
    query = select(Order).where(Order.id == order_id, Order.user_id == user_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    order = session.scalar(query)
    if order is None:
        raise NotFound("order_not_found", "You have no order with that id.")
    return order


def get_order(session: Session, user_id: int, order_id: int) -> dict[str, Any]:
    return _order(_find_order(session, user_id, order_id))


def cancel_order(session: Session, user_id: int, order_id: int) -> dict[str, Any]:
    order = _find_order(session, user_id, order_id, lock=True)
    now = datetime.now(UTC)
    status = order_status(order, now)
    if status not in CANCELLABLE:
        raise Conflict(
            "cannot_cancel",
            f"This order is {status}. Only PLACED or ACCEPTED orders can be cancelled.",
        )
    order.cancelled_at = now
    session.commit()
    return _order(order)
