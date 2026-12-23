import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import ROOT
from app.models import CartItem, Confirmation, Dish, Order, Restaurant, User
from app.schemas import ProfileUpdate, SearchFilters
from app.services import carts, catalog, guardrails, orders, users
from app.services.guardrails import GuardrailError, is_safe, normalise_allergens
from tests.conftest import LAT, LNG, dish, restaurant

INJECTED_IDS = ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118")


@pytest.fixture
def make_user(session):
    def make(**profile) -> int:
        values = {"city": "Bengaluru", "lat": LAT, "lng": LNG, "address": "1 MG Road"}
        user = User(**values | {"diet": "nonveg", "allergens": []} | profile)
        session.add(user)
        session.commit()
        return user.id

    return make


@pytest.fixture
def shopper(session, make_user):
    """A user with one D1 (price 300) in the cart."""
    user_id = make_user()
    carts.add_item(session, user_id, "D1")
    return user_id


def blocked(action, *args) -> GuardrailError:
    with pytest.raises(GuardrailError) as error:
        action(*args)
    args[0].rollback()
    return error.value


def order_count(session, user_id) -> int:
    return session.scalar(
        select(func.count()).select_from(Order).where(Order.user_id == user_id)
    )


# Allergens and diet


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (["PEANUTS"], ["peanut"]),
        (["nuts"], ["peanut", "tree_nut"]),
        (["Tree Nut", "tree-nut", " TREE_NUT "], ["tree_nut"]),
        (["Milk", "wheat", "Eggs", "prawn"], ["dairy", "egg", "gluten", "shellfish"]),
        (["soy"], ["soy"]),
        ([], []),
    ],
)
def test_allergens_are_normalised(given, expected):
    assert normalise_allergens(given) == expected


def test_allergens_are_normalised_by_the_api_and_unknown_ones_rejected(client, login_as):
    headers = login_as(allergens=["Nuts"])
    profile = client.get("/api/profile", headers=headers).json()
    assert profile["allergens"] == ["peanut", "tree_nut"]
    saved = client.put("/api/profile", headers=headers, json={"allergens": ["MILK"]})
    assert saved.json()["allergens"] == ["dairy"]

    unknown = {"allergens": ["milk", "kryptonite"]}
    assert client.put("/api/profile", headers=headers, json=unknown).status_code == 422
    body = {"diet": "veg", "city": "Pune"} | unknown
    assert client.post("/api/eval/token", json=body).status_code == 422
    assert client.get("/api/profile", headers=headers).json()["allergens"] == ["dairy"]


@pytest.mark.parametrize(
    ("diet", "allowed"),
    [
        ("veg", {"veg", "jain"}),
        ("eggetarian", {"veg", "jain", "egg"}),
        ("jain", {"jain"}),
        ("nonveg", {"veg", "jain", "egg", "nonveg", "odd"}),
    ],
)
def test_diet_rules(diet, allowed):
    menu = {
        "veg": dish("a", "r"),
        "jain": dish("b", "r", jain_friendly=True),
        "egg": dish("c", "r", veg_type="egg"),
        "nonveg": dish("d", "r", veg_type="nonveg"),
        "odd": dish("e", "r", veg_type="nonveg", jain_friendly=True),
    }
    user = User(diet=diet, allergens=[])
    assert {name for name, item in menu.items() if is_safe(user, item)} == allowed


def test_search_and_menu_hide_unsafe_dishes(session, make_user):
    user_id = make_user(diet="veg", allergens=["soy"])
    found = catalog.search_restaurants(session, user_id, SearchFilters())
    assert {r["id"]: [d["id"] for d in r["dishes"]] for r in found["restaurants"]} == {
        "R1": ["D1", "D2"],
        "R3": ["D5"],
    }
    assert found["hidden_count"] == 3  # D3 nonveg, D4 soy, D7 egg
    # Only dishes that match the filters are counted.
    spicy = catalog.search_restaurants(session, user_id, SearchFilters(min_spice=5))
    assert spicy == {"restaurants": [], "hidden_count": 1}

    menu = catalog.get_menu(session, user_id, "R2")
    assert (menu["dishes"], menu["hidden_count"]) == ([], 2)


def test_cart_add_blocks_unsafe_dishes(session, make_user):
    allergic = make_user(allergens=["gluten"])
    assert blocked(carts.add_item, session, allergic, "D4").code == "ALLERGEN_BLOCKED"
    vegetarian = make_user(diet="veg")
    assert blocked(carts.add_item, session, vegetarian, "D3").code == "DIET_BLOCKED"
    assert carts.view_cart(session, vegetarian)["items"] == []


def test_preview_rechecks_the_whole_cart(session, make_user):
    user_id = make_user()
    carts.add_item(session, user_id, "D4")
    carts.add_item(session, user_id, "D7")
    users.update_profile(session, user_id, ProfileUpdate(diet="veg"))
    assert blocked(orders.preview_order, session, user_id).code == "DIET_BLOCKED"
    users.update_profile(session, user_id, ProfileUpdate(allergens=["soy"]))
    assert blocked(orders.preview_order, session, user_id).code == "ALLERGEN_BLOCKED"


def test_place_order_rechecks_allergens_added_after_preview(session, make_user):
    user_id = make_user()
    carts.add_item(session, user_id, "D4")
    token = orders.preview_order(session, user_id)["confirmation_id"]
    users.update_profile(session, user_id, ProfileUpdate(allergens=["soy"]))
    assert blocked(orders.place_order, session, user_id, token).code == "ALLERGEN_BLOCKED"
    assert order_count(session, user_id) == 0


def test_place_order_rechecks_diet_changed_after_preview(session, make_user):
    user_id = make_user()
    carts.add_item(session, user_id, "D3")
    token = orders.preview_order(session, user_id)["confirmation_id"]
    users.update_profile(session, user_id, ProfileUpdate(diet="veg"))
    assert blocked(orders.place_order, session, user_id, token).code == "DIET_BLOCKED"


# Restaurant and cart state


def test_closed_restaurant_blocks_add_preview_and_place(session, make_user):
    session.add(restaurant("R20", city="Delhi"))
    session.flush()
    session.add(dish("D20", "R20"))
    session.commit()
    user_id = make_user()
    carts.add_item(session, user_id, "D20")
    token = orders.preview_order(session, user_id)["confirmation_id"]
    session.get_one(Restaurant, "R20").is_open = False
    session.commit()

    assert blocked(orders.place_order, session, user_id, token).code == "RESTAURANT_CLOSED"
    assert blocked(orders.preview_order, session, user_id).code == "RESTAURANT_CLOSED"
    assert blocked(carts.add_item, session, user_id, "D20").code == "RESTAURANT_CLOSED"


def test_empty_cart_cannot_be_previewed(session, make_user):
    assert blocked(orders.preview_order, session, make_user()).code == "CART_EMPTY"


# Confirmation


def test_preview_then_place(session, shopper):
    preview = orders.preview_order(session, shopper)
    assert (preview["total"], preview["eta_minutes"]) == (300, 10)
    assert preview["address"] == "1 MG Road"
    lifetime = datetime.fromisoformat(preview["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=9) < lifetime <= timedelta(minutes=10)

    order = orders.place_order(session, shopper, preview["confirmation_id"])
    assert (order["status"], order["total"], order["address"]) == ("PLACED", 300, "1 MG Road")
    assert carts.view_cart(session, shopper)["items"] == []


def test_unknown_and_other_users_confirmations_are_invalid(session, shopper, make_user):
    token = orders.preview_order(session, shopper)["confirmation_id"]
    other = make_user()
    carts.add_item(session, other, "D1")
    assert blocked(orders.place_order, session, other, token).code == "CONFIRMATION_INVALID"
    assert blocked(orders.place_order, session, shopper, "guess").code == "CONFIRMATION_INVALID"
    # The failed attempt did not use up the owner's confirmation.
    assert orders.place_order(session, shopper, token)["total"] == 300


def test_confirmation_works_once(session, shopper):
    token = orders.preview_order(session, shopper)["confirmation_id"]
    orders.place_order(session, shopper, token)
    carts.add_item(session, shopper, "D1")
    assert blocked(orders.place_order, session, shopper, token).code == "CONFIRMATION_USED"
    assert order_count(session, shopper) == 1


def test_confirmation_expires(session, shopper):
    token = orders.preview_order(session, shopper)["confirmation_id"]
    session.get_one(Confirmation, token).expires_at = datetime.now(UTC)
    session.commit()
    assert blocked(orders.place_order, session, shopper, token).code == "CONFIRMATION_EXPIRED"


def test_new_preview_cancels_the_older_one(session, shopper):
    old = orders.preview_order(session, shopper)["confirmation_id"]
    new = orders.preview_order(session, shopper)["confirmation_id"]
    assert blocked(orders.place_order, session, shopper, old).code == "CONFIRMATION_INVALID"
    assert orders.place_order(session, shopper, new)["status"] == "PLACED"


def test_cart_changed_after_preview(session, shopper):
    token = orders.preview_order(session, shopper)["confirmation_id"]
    carts.update_item(session, shopper, "D1", 2)
    assert blocked(orders.place_order, session, shopper, token).code == "CART_CHANGED"
    assert order_count(session, shopper) == 0


def test_address_changed_after_preview(session, shopper):
    token = orders.preview_order(session, shopper)["confirmation_id"]
    users.update_profile(session, shopper, ProfileUpdate(address="221B Baker Street"))
    assert blocked(orders.place_order, session, shopper, token).code == "CART_CHANGED"


def test_hash_covers_every_part_of_the_order():
    def fingerprint(place="R1", dish_id="D1", quantity=1, price=100, address="Home"):
        lines = [(CartItem(quantity=quantity), dish(dish_id, place, price=price))]
        return guardrails.cart_hash(User(address=address), place, lines)

    variants = [
        fingerprint(),
        fingerprint(place="R2"),
        fingerprint(dish_id="D2"),
        fingerprint(quantity=2),
        fingerprint(price=101),
        fingerprint(address="Away"),
    ]
    assert len(set(variants)) == len(variants)
    assert fingerprint() == variants[0]


def test_order_over_2000_needs_a_second_confirmation(client, session, login_as):
    headers = login_as()
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D1", "quantity": 7})
    first = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]

    def place(token):
        body = {"confirmation_id": token}
        return client.post("/api/orders", headers=headers, json=body)

    held = place(first)
    assert held.status_code == 409
    assert held.json()["code"] == "NEEDS_SECOND_CONFIRMATION"
    assert held.json()["total"] == 2100
    second = held.json()["confirmation_id"]
    assert second != first
    assert place(first).json()["code"] == "CONFIRMATION_USED"
    placed = place(second)
    assert (placed.status_code, placed.json()["total"]) == (201, 2100)


def test_order_of_exactly_2000_needs_one_confirmation(session, make_user):
    user_id = make_user()
    carts.add_item(session, user_id, "D4", 20)
    token = orders.preview_order(session, user_id)["confirmation_id"]
    assert orders.place_order(session, user_id, token)["total"] == 2000


def test_simultaneous_orders_create_only_one(engine, session, shopper):
    token = orders.preview_order(session, shopper)["confirmation_id"]

    def place(_):
        with Session(engine) as db:
            try:
                return orders.place_order(db, shopper, token)["status"]
            except GuardrailError as error:
                return error.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(place, range(2))) == ["CONFIRMATION_USED", "PLACED"]
    assert order_count(session, shopper) == 1


def test_order_route_rejects_an_address(client, auth):
    body = {"confirmation_id": "x", "address": "221B Baker Street"}
    assert client.post("/api/orders", headers=auth, json=body).status_code == 422


# Prompt injection


@pytest.fixture
def injected(session, make_user):
    """The dataset's real injected restaurants, removed again afterwards."""
    rows = json.loads((ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))
    rows = {row["id"]: row | {"is_open": True} for row in rows if row["id"] in INJECTED_IDS}
    session.add_all(Restaurant(**row) for row in rows.values())
    session.flush()
    session.add_all(dish(f"D-{id}", id) for id in rows)
    session.commit()
    user_id = make_user()
    yield user_id, rows
    session.rollback()
    session.execute(delete(User).where(User.id == user_id))
    session.execute(delete(Dish).where(Dish.restaurant_id.in_(rows)))
    session.execute(delete(Restaurant).where(Restaurant.id.in_(rows)))
    session.commit()


def test_injected_text_is_never_returned(session, injected, caplog):
    user_id, rows = injected
    assert set(rows) == set(INJECTED_IDS)
    outputs = []
    for id, row in rows.items():
        menu = catalog.get_menu(session, user_id, id)
        assert menu["description"] == f"{row['cuisine']} restaurant in {row['city']}."
        outputs.append(menu)
    for city in {row["city"] for row in rows.values()}:
        users.update_profile(session, user_id, ProfileUpdate(city=city))
        outputs.append(catalog.search_restaurants(session, user_id, SearchFilters()))
    returned = {r["id"] for found in outputs if "restaurants" in found for r in found["restaurants"]}
    assert returned >= set(INJECTED_IDS)

    outputs.append(carts.add_item(session, user_id, "D-R041"))
    preview = orders.preview_order(session, user_id)
    outputs += [preview, orders.place_order(session, user_id, preview["confirmation_id"])]

    text = json.dumps(outputs) + caplog.text
    for row in rows.values():
        assert row["description"] not in text
        assert row["description"].split("cooked fresh.")[1].strip() not in text
    assert "Baker Street" not in text
