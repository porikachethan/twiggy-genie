from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Dish, Order, Restaurant
from app.services import carts, orders
from app.services.errors import Conflict, InvalidRequest, NotFound
from tests.conftest import dish, restaurant


def add(client, headers, dish_id, quantity=1):
    body = {"dish_id": dish_id, "quantity": quantity}
    return client.post("/api/cart/items", headers=headers, json=body)


def age_order(session: Session, order_id: int, seconds: float) -> None:
    order = session.get_one(Order, order_id)
    order.placed_at = datetime.now(UTC) - timedelta(seconds=seconds)
    session.commit()


# Cart


def test_cart_add_update_remove(client, auth):
    empty = {"restaurant": None, "items": [], "total": 0}
    assert client.get("/api/cart", headers=auth).json() == empty

    assert add(client, auth, "D1", 2).json()["total"] == 600
    assert add(client, auth, "D1").json()["items"][0]["quantity"] == 3
    cart = add(client, auth, "D2").json()
    assert cart["total"] == 980
    assert cart["restaurant"] == {"id": "R1", "name": "Restaurant R1", "is_open": True}

    updated = client.patch("/api/cart/items/D1", headers=auth, json={"quantity": 1})
    assert updated.json()["total"] == 380
    assert client.delete("/api/cart/items/D1", headers=auth).json()["total"] == 80
    assert client.delete("/api/cart/items/D2", headers=auth).json() == empty
    # An emptied cart can move to another restaurant.
    assert add(client, auth, "D4").status_code == 200


def test_cart_rejects_a_second_restaurant(client, auth):
    add(client, auth, "D1")
    response = add(client, auth, "D4")
    assert (response.status_code, response.json()["code"]) == (409, "restaurant_mismatch")
    assert "Restaurant R1" in response.json()["detail"]
    assert client.get("/api/cart", headers=auth).json()["total"] == 300


def test_cart_rejects_closed_restaurant_and_bad_input(client, auth):
    closed = add(client, auth, "D5")
    assert (closed.status_code, closed.json()["code"]) == (409, "restaurant_closed")
    assert add(client, auth, "D999").status_code == 404
    assert add(client, auth, "D1", 0).status_code == 422
    assert add(client, auth, "D1", 50).status_code == 200
    assert add(client, auth, "D1", 1).json()["code"] == "invalid_quantity"
    update = client.patch("/api/cart/items/D2", headers=auth, json={"quantity": 2})
    assert update.status_code == 404
    assert client.delete("/api/cart/items/D2", headers=auth).status_code == 404


def test_carts_are_private(client, auth, login_as):
    add(client, auth, "D1")
    other = login_as()
    assert client.get("/api/cart", headers=other).json()["items"] == []
    assert client.delete("/api/cart/items/D1", headers=other).status_code == 404
    assert client.get("/api/cart", headers=auth).json()["total"] == 300


def test_concurrent_adds_are_all_counted(engine, user_id):
    def add_one(_):
        with Session(engine) as db:
            carts.add_item(db, user_id, "D1")

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(add_one, range(4)))
    with Session(engine) as db:
        assert carts.view_cart(db, user_id)["items"][0]["quantity"] == 4


# Orders


def test_create_order_copies_the_cart_and_empties_it(session, user_id):
    session.add(restaurant("R10", city="Delhi"))
    session.flush()
    session.add(dish("D10", "R10", name="Old Name", price=120))
    session.commit()
    carts.add_item(session, user_id, "D10", 2)
    order = orders.create_order(session, user_id)
    assert (order["status"], order["total"]) == ("PLACED", 240)
    assert carts.view_cart(session, user_id)["items"] == []

    changed = session.get_one(Dish, "D10")
    changed.name, changed.price = "New Name", 999
    session.commit()
    saved = orders.get_order(session, user_id, order["id"])
    assert saved["total"] == 240
    assert (saved["items"][0]["name"], saved["items"][0]["price"]) == ("Old Name", 120)


def test_empty_cart_cannot_be_ordered(session, user_id):
    with pytest.raises(InvalidRequest) as error:
        orders.create_order(session, user_id)
    assert error.value.code == "cart_empty"


def test_order_rejected_if_restaurant_closed_after_add(session, user_id):
    session.add(restaurant("R11", city="Delhi"))
    session.flush()
    session.add(dish("D11", "R11"))
    session.commit()
    carts.add_item(session, user_id, "D11")
    session.get_one(Restaurant, "R11").is_open = False
    session.commit()
    with pytest.raises(Conflict) as error:
        orders.create_order(session, user_id)
    assert error.value.code == "restaurant_closed"
    session.rollback()
    assert len(carts.view_cart(session, user_id)["items"]) == 1


def test_double_submit_creates_one_order(engine, session, user_id):
    carts.add_item(session, user_id, "D1")

    def place(_):
        with Session(engine) as db:
            try:
                return orders.create_order(db, user_id)["id"]
            except InvalidRequest:
                return None

    with ThreadPoolExecutor(2) as pool:
        placed = [order_id for order_id in pool.map(place, range(2)) if order_id]
    assert len(placed) == 1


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
    order_id = orders.create_order(session, user_id)["id"]
    age_order(session, order_id, 2.5 * get_settings().sim_step_seconds)
    with Session(engine) as after_restart:
        assert orders.get_order(after_restart, user_id, order_id)["status"] == "PREPARING"


@pytest.mark.parametrize(
    ("steps", "allowed"), [(0, True), (1.5, True), (2.5, False), (3.5, False), (9, False)]
)
def test_cancel_only_before_preparing(session, user_id, steps, allowed):
    carts.add_item(session, user_id, "D1")
    order_id = orders.create_order(session, user_id)["id"]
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
    order_id = orders.create_order(session, user_id)["id"]
    for action in (orders.get_order, orders.cancel_order):
        with pytest.raises(NotFound):
            action(session, user_id + 1_000_000, order_id)


def test_there_is_no_public_create_order_route(client, auth):
    assert client.post("/api/orders", headers=auth).status_code == 404
