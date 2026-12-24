import pytest

from app.services.geo import eta_minutes, haversine_km


@pytest.fixture
def search(client, auth):
    def run(**params) -> dict[str, list[str]]:
        response = client.get("/api/restaurants", headers=auth, params=params)
        assert response.status_code == 200, response.text
        return {r["id"]: [d["id"] for d in r["dishes"]] for r in response.json()["restaurants"]}

    return run


def test_eta_formula():
    km = haversine_km(12.968, 77.5871, 13.068, 77.5871)
    assert km == pytest.approx(11.12, abs=0.01)
    assert eta_minutes(10, km) == 43
    assert eta_minutes(10, 0) == 10


def test_search_is_limited_to_the_users_city(client, search, login_as):
    assert search() == {"R1": ["D1", "D2", "D3"], "R2": ["D4", "D7"], "R3": ["D5"]}
    pune = client.get("/api/restaurants", headers=login_as("Pune")).json()
    assert [r["id"] for r in pune["restaurants"]] == ["R4"]


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"cuisine": "chinese"}, {"R2": ["D4", "D7"]}),
        ({"veg": True}, {"R1": ["D1", "D2"], "R2": ["D4"], "R3": ["D5"]}),
        ({"veg": False, "cuisine": "Chinese"}, {"R2": ["D4", "D7"]}),
        ({"max_price": 80}, {"R1": ["D2"]}),
        ({"min_rating": 4.5}, {"R1": ["D1", "D2", "D3"]}),
        ({"max_eta": 10}, {"R1": ["D1", "D3"], "R3": ["D5"]}),
        ({"max_eta": 42, "cuisine": "Chinese"}, {}),
        ({"max_eta": 43, "cuisine": "Chinese"}, {"R2": ["D4", "D7"]}),
        ({"min_spice": 4}, {"R1": ["D1", "D3"]}),
        ({"q": "dosa"}, {"R1": ["D1", "D2"]}),
        ({"q": "dosa masala"}, {"R1": ["D1"]}),
        ({"q": "%"}, {"R2": ["D4"]}),
    ],
)
def test_filters(search, params, expected):
    assert search(**params) == expected


def test_all_dish_filters_must_match_the_same_dish(search):
    # R1 has a spicy dosa (300) and a cheap dosa (80), but no cheap spicy one.
    assert search(q="dosa", min_spice=4) == {"R1": ["D1"]}
    assert search(q="dosa", max_price=100) == {"R1": ["D2"]}
    assert search(q="dosa", min_spice=4, max_price=100) == {}


def test_search_needs_a_city(client, auth):
    client.put("/api/profile", headers=auth, json={"city": None})
    response = client.get("/api/restaurants", headers=auth)
    assert (response.status_code, response.json()["code"]) == (400, "city_required")


def test_menu(client, auth):
    menu = client.get("/api/restaurants/R2/menu", headers=auth).json()
    assert menu["id"] == "R2"
    assert [d["id"] for d in menu["dishes"]] == ["D4", "D7"]
    assert menu["dishes"][0]["allergens"] == ["gluten", "soy"]
    assert menu["dishes"][0]["eta_minutes"] == 43


def test_unknown_menu_and_missing_auth(client, auth):
    assert client.get("/api/restaurants/R999/menu", headers=auth).status_code == 404
    assert client.get("/api/restaurants/R1/menu").status_code == 401
    assert client.get("/api/restaurants").status_code == 401


def test_nul_byte_is_a_client_error(client, auth):
    response = client.get("/api/restaurants", headers=auth, params={"q": "\x00"})
    assert response.status_code == 422


def test_query_finds_a_restaurant_by_name_when_no_dish_matches(client, auth):
    def search(q):
        found = client.get("/api/restaurants", headers=auth, params={"q": q}).json()
        return {r["id"]: [d["id"] for d in r["dishes"]] for r in found["restaurants"]}

    assert search("restaurant r2") == {"R2": ["D4", "D7"]}
    assert search("restaurant r99") == {}


def test_part_of_a_cuisine_name_is_enough(client, auth):
    found = client.get("/api/restaurants", headers=auth, params={"cuisine": "indian"}).json()
    assert {r["id"] for r in found["restaurants"]} == {"R1", "R3"}
