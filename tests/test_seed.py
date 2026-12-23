import json

from sqlalchemy import func, select

from app.models import Dish, Restaurant
from app.seed import seed


def test_seeding_twice_updates_without_duplicates(session, tmp_path):
    place = {
        "id": "R900", "name": "Seeded", "city": "Chennai", "cuisine": "Biryani",
        "description": "x", "lat": 13.0, "lng": 80.2, "rating": 4.1,
        "open_hours": "10:00-23:00", "is_open": True, "price_band": 1,
    }  # fmt: skip
    dishes = [
        {
            "id": f"D90{n}", "restaurant_id": "R900", "name": f"Dish {n}", "veg_type": "veg",
            "jain_friendly": True, "spice_level": 2, "allergens": ["dairy"], "price": 100,
            "prep_minutes": 10, "rating": 4.0,
        }
        for n in range(3)
    ]  # fmt: skip

    def write():
        (tmp_path / "restaurants.json").write_text(json.dumps([place]), encoding="utf-8")
        (tmp_path / "dishes.json").write_text(json.dumps(dishes), encoding="utf-8")

    def counts():
        return [session.scalar(select(func.count()).select_from(m)) for m in (Restaurant, Dish)]

    write()
    assert seed(session, tmp_path) == (1, 3)
    after_first = counts()
    dishes[0]["price"] = 150
    write()
    seed(session, tmp_path)
    assert counts() == after_first
    assert session.scalar(select(Dish.price).where(Dish.id == "D900")) == 150
