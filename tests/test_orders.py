from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Dish, Order
from app.services import carts, orders
from app.services.errors import Conflict, NotFound
from tests.conftest import dish, restaurant


def place(session: Session, user_id: int) -> dict:
    preview = orders.preview_order(session, user_id)
    return orders.place_order(session, user_id, preview["confirmation_id"])


def age_order(session: Session, order_id: int, seconds: float) -> None:
    order = session.get_one(Order, order_id)
    order.placed_at = datetime.now(UTC) - timedelta(seconds=seconds)
    session.commit()


def test_create_order_copies_the_cart_and_empties_it(session, user_id):
    session.add(restaurant("R10", city="Delhi"))
    session.flush()
    session.add(dish("D10", "R10", name="Old Name", price=120))
    session.commit()
    carts.add_item(session, user_id, "D10", 2)
    order = place(session, user_id)
    assert (order["status"], order["total"]) == ("PLACED", 240)
    assert carts.view_cart(session, user_id)["items"] == []

    changed = session.get_one(Dish, "D10")
    changed.name, changed.price = "New Name", 999
    session.commit()
    saved = orders.get_order(session, user_id, order["id"])
    assert saved["total"] == 240
    assert (saved["items"][0]["name"], saved["items"][0]["price"]) == ("Old Name", 120)


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        (-1, "PLACED"),
        (0, "PLACED"),
        (0.99, "PLACED"),
        (1, "ACCEPTED"),
        (2, "PREPARING"),
        (3, "OUT_FOR_DELIVERY"),
        (4, "DELIVERED"),
        (1000, "DELIVERED"),
    ],
)
def test_status_follows_the_clock(steps, expected):
    placed = datetime(2026, 1, 1, tzinfo=UTC)
    now = placed + timedelta(seconds=steps * get_settings().sim_step_seconds)
    assert orders.order_status(Order(placed_at=placed), now) == expected


def test_status_is_read_from_stored_timestamps(engine, session, user_id):
    carts.add_item(session, user_id, "D1")
    order_id = place(session, user_id)["id"]
    age_order(session, order_id, 2.5 * get_settings().sim_step_seconds)
    with Session(engine) as after_restart:
        assert orders.get_order(after_restart, user_id, order_id)["status"] == "PREPARING"


@pytest.mark.parametrize(
    ("steps", "allowed"), [(0, True), (1.5, True), (2.5, False), (3.5, False), (9, False)]
)
def test_cancel_only_before_preparing(session, user_id, steps, allowed):
    carts.add_item(session, user_id, "D1")
    order_id = place(session, user_id)["id"]
    age_order(session, order_id, steps * get_settings().sim_step_seconds)
    if allowed:
        assert orders.cancel_order(session, user_id, order_id)["status"] == "CANCELLED"
        age_order(session, order_id, 1000 * get_settings().sim_step_seconds)
        assert orders.get_order(session, user_id, order_id)["status"] == "CANCELLED"
    with pytest.raises(Conflict) as error:
        orders.cancel_order(session, user_id, order_id)
    assert error.value.code == "cannot_cancel"


def test_orders_are_private(session, user_id):
    carts.add_item(session, user_id, "D1")
    order_id = place(session, user_id)["id"]
    for action in (orders.get_order, orders.cancel_order):
        with pytest.raises(NotFound):
            action(session, user_id + 1_000_000, order_id)
