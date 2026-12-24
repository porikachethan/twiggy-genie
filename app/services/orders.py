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
from app.services import guardrails
from app.services.carts import cart_lines, empty_cart, lock_cart
from app.services.errors import Conflict, InvalidRequest, NotFound
from app.services.geo import eta_minutes, haversine_km
from app.services.guardrails import GuardrailError
from app.services.users import lock_user

STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLED = "CANCELLED"
FINAL = ("DELIVERED", CANCELLED)
CANCELLABLE = ("PLACED", "ACCEPTED")


def order_status(order: Order, now: datetime | None = None) -> str:
    if order.cancelled_at is not None:
        return CANCELLED
    elapsed = ((now or datetime.now(UTC)) - order.placed_at).total_seconds()
    steps = int(max(elapsed, 0) // get_settings().sim_step_seconds)
    return STAGES[min(steps, len(STAGES) - 1)]


def _item(dish_id: str, name: str, price: int, quantity: int) -> dict[str, Any]:
    return {
        "dish_id": dish_id,
        "name": name,
        "price": price,
        "quantity": quantity,
        "line_total": price * quantity,
    }


def _total(lines: guardrails.CartLines) -> int:
    return sum(dish.price * item.quantity for item, dish in lines)


def _order(order: Order) -> dict[str, Any]:
    return {
        "id": order.id,
        "status": order_status(order),
        "restaurant": {"id": order.restaurant_id, "name": order.restaurant_name},
        "items": [
            _item(item.dish_id, item.name, item.price, item.quantity)
            for item in order.items
        ],
        "total": order.total,
        "address": order.address,
        "lat": order.lat,
        "lng": order.lng,
        "placed_at": order.placed_at.isoformat(),
        "cancelled_at": order.cancelled_at and order.cancelled_at.isoformat(),
    }


def preview_order(session: Session, user_id: int) -> dict[str, Any]:
    """Check the cart and describe the order, with a one-time id to confirm it."""
    user = lock_user(session, user_id)
    cart = lock_cart(session, user_id)
    lines = cart_lines(session, user_id)
    if not lines or cart.restaurant_id is None:
        raise GuardrailError("CART_EMPTY", "Your cart is empty.")
    if user.lat is None or user.lng is None:
        raise InvalidRequest("location_required", "Set your delivery address in your profile.")
    restaurant = session.get_one(Restaurant, cart.restaurant_id, populate_existing=True)
    dishes = [dish for _, dish in lines]
    guardrails.ensure_open(restaurant)
    guardrails.ensure_safe(user, dishes)

    total = _total(lines)
    confirmation = guardrails.issue_confirmation(
        session, user_id, guardrails.cart_hash(user, restaurant.id, lines), total
    )
    distance = haversine_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    preview = {
        "restaurant": {"id": restaurant.id, "name": restaurant.name},
        "items": [_item(dish.id, dish.name, dish.price, item.quantity) for item, dish in lines],
        "total": total,
        "eta_minutes": eta_minutes(max(dish.prep_minutes for dish in dishes), distance),
        "address": user.address,
        "lat": user.lat,
        "lng": user.lng,
        "confirmation_id": confirmation.id,
        "expires_at": confirmation.expires_at.isoformat(),
    }
    session.commit()
    return preview


def place_order(session: Session, user_id: int, confirmation_id: str) -> dict[str, Any]:
    """Place the previewed order and empty the cart, all in one transaction.

    Locks are always taken in the order user, cart, confirmation. Simultaneous
    calls take turns, and the later one finds the confirmation already used.
    """
    user = lock_user(session, user_id)
    cart = lock_cart(session, user_id)
    confirmation = guardrails.lock_confirmation(session, user_id, confirmation_id)
    lines = cart_lines(session, user_id)
    hash_ = guardrails.cart_hash(user, cart.restaurant_id, lines)
    guardrails.ensure_unchanged(confirmation, hash_)
    restaurant = session.get_one(Restaurant, cart.restaurant_id, populate_existing=True)
    guardrails.ensure_open(restaurant)
    guardrails.ensure_safe(user, [dish for _, dish in lines])

    now = datetime.now(UTC)
    total = _total(lines)
    confirmation.used_at = now
    if total > guardrails.SECOND_CONFIRMATION_ABOVE and confirmation.stage == 1:
        second = guardrails.issue_confirmation(session, user_id, hash_, total, stage=2)
        details = {
            "total": total,
            "confirmation_id": second.id,
            "expires_at": second.expires_at.isoformat(),
        }
        session.commit()  # Keep the used first id and the new second one.
        raise GuardrailError(
            "NEEDS_SECOND_CONFIRMATION",
            f"This order costs {total}, which is over {guardrails.SECOND_CONFIRMATION_ABOVE}. "
            "Ask the user to confirm again, then use the new confirmation id.",
            details,
        )

    order = Order(
        user_id=user_id,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        total=total,
        address=user.address,
        lat=user.lat,
        lng=user.lng,
        placed_at=now,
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
