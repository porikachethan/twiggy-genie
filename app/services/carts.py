"""The user's cart. It holds dishes from one restaurant at a time."""

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Cart, CartItem, Dish, Restaurant
from app.services.errors import Conflict, InvalidRequest, NotFound

MAX_QUANTITY = 50


def lock_cart(session: Session, user_id: int) -> Cart:
    """Return the user's cart, creating it if needed, locked until commit.

    The lock makes concurrent changes and checkouts by one user take turns.
    """
    query = select(Cart).where(Cart.user_id == user_id).with_for_update()
    cart = session.scalar(query)
    if cart is None:
        session.execute(insert(Cart).values(user_id=user_id).on_conflict_do_nothing())
        cart = session.scalars(query).one()
    return cart


def cart_lines(session: Session, user_id: int) -> list[tuple[CartItem, Dish]]:
    rows = session.execute(
        select(CartItem, Dish)
        .join(Cart, Cart.id == CartItem.cart_id)
        .join(Dish, Dish.id == CartItem.dish_id)
        .where(Cart.user_id == user_id)
        .order_by(CartItem.id)
    )
    return [(item, dish) for item, dish in rows]


def ensure_open(restaurant: Restaurant) -> None:
    if not restaurant.is_open:
        raise Conflict(
            "restaurant_closed", f"{restaurant.name} is closed and is not taking orders."
        )


def _find_item(session: Session, user_id: int, dish_id: str) -> CartItem | None:
    return session.scalar(
        select(CartItem)
        .join(Cart, Cart.id == CartItem.cart_id)
        .where(Cart.user_id == user_id, CartItem.dish_id == dish_id)
    )


def _require_item(session: Session, user_id: int, dish_id: str) -> CartItem:
    item = _find_item(session, user_id, dish_id)
    if item is None:
        raise NotFound("item_not_in_cart", "That dish is not in your cart.")
    return item


def _check_quantity(quantity: int) -> None:
    if not 1 <= quantity <= MAX_QUANTITY:
        raise InvalidRequest(
            "invalid_quantity", f"Quantity must be between 1 and {MAX_QUANTITY} per dish."
        )


def view_cart(session: Session, user_id: int) -> dict[str, Any]:
    restaurant = session.scalar(
        select(Restaurant)
        .join(Cart, Cart.restaurant_id == Restaurant.id)
        .where(Cart.user_id == user_id)
    )
    items = [
        {
            "dish_id": dish.id,
            "name": dish.name,
            "price": dish.price,
            "quantity": item.quantity,
            "line_total": dish.price * item.quantity,
        }
        for item, dish in cart_lines(session, user_id)
    ]
    return {
        "restaurant": restaurant
        and {"id": restaurant.id, "name": restaurant.name, "is_open": restaurant.is_open},
        "items": items,
        "total": sum(item["line_total"] for item in items),
    }


def add_item(session: Session, user_id: int, dish_id: str, quantity: int = 1) -> dict[str, Any]:
    """Add a dish; adding one that is already there increases its quantity."""
    _check_quantity(quantity)
    dish = session.get(Dish, dish_id)
    if dish is None:
        raise NotFound("dish_not_found", "No dish has that id.")
    restaurant = session.get_one(Restaurant, dish.restaurant_id)
    ensure_open(restaurant)

    cart = lock_cart(session, user_id)
    if cart.restaurant_id not in (None, restaurant.id):
        current = session.get_one(Restaurant, cart.restaurant_id)
        raise Conflict(
            "restaurant_mismatch",
            f"Your cart has items from {current.name} ({current.id}), but this dish is from "
            f"{restaurant.name} ({restaurant.id}). Empty the cart first to switch restaurants.",
        )
    cart.restaurant_id = restaurant.id
    item = _find_item(session, user_id, dish_id)
    if item is None:
        session.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity))
    else:
        _check_quantity(item.quantity + quantity)
        item.quantity += quantity
    session.commit()
    return view_cart(session, user_id)


def update_item(session: Session, user_id: int, dish_id: str, quantity: int) -> dict[str, Any]:
    _check_quantity(quantity)
    lock_cart(session, user_id)
    _require_item(session, user_id, dish_id).quantity = quantity
    session.commit()
    return view_cart(session, user_id)


def remove_item(session: Session, user_id: int, dish_id: str) -> dict[str, Any]:
    cart = lock_cart(session, user_id)
    session.delete(_require_item(session, user_id, dish_id))
    session.flush()
    if not cart_lines(session, user_id):
        cart.restaurant_id = None
    session.commit()
    return view_cart(session, user_id)


def empty_cart(session: Session, cart: Cart) -> None:
    """Clear a cart locked by the caller, who also commits."""
    session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
