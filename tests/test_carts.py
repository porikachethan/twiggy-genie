from concurrent.futures import ThreadPoolExecutor

from sqlalchemy.orm import Session

from app.services import carts


def add(client, headers, dish_id, quantity=1):
    body = {"dish_id": dish_id, "quantity": quantity}
    return client.post("/api/cart/items", headers=headers, json=body)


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
    assert (closed.status_code, closed.json()["code"]) == (409, "RESTAURANT_CLOSED")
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
