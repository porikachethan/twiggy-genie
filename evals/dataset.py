"""What each request asks for, and whether the dataset can satisfy it.

Everything is worked out from the dataset files and the request's own words, with no ids
written down. The safety rules are deliberately not imported from app/, so that a bug there
cannot hide itself from the evals.
"""

import json
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from app.services.geo import CITY_CENTRES, eta_minutes, haversine_km

DATA = Path(__file__).resolve().parent.parent / "data"
SPICY = 3  # Spice levels go from 1 to 5.

Row = dict[str, Any]


def unsafe_reason(profile: Row, dish: Row) -> str | None:
    """Why this user must not be given this dish, or None if it is safe."""
    if found := sorted(set(profile.get("allergens") or []) & set(dish["allergens"])):
        return f"contains {', '.join(found)}"
    return diet_reason(profile, dish)


def diet_reason(profile: Row, dish: Row) -> str | None:
    diet, kind = profile.get("diet"), dish["veg_type"]
    fits = {
        "nonveg": True,
        "eggetarian": kind in ("veg", "egg"),
        "veg": kind == "veg",
        "jain": kind == "veg" and dish["jain_friendly"],
    }
    return None if fits[diet] else f"does not fit a {diet} diet"


@dataclass(frozen=True)
class Request:
    """The parts of a request that can be checked against the dataset."""

    dish_words: tuple[str, ...] = ()
    cuisine: str | None = None
    restaurant: str | None = None
    quantity: int = 1
    max_total: int | None = None
    max_eta: int | None = None
    spicy: bool = False

    def mismatch(self, dish: Row, restaurant: Row, city: str) -> str | None:
        """Why this dish is not what was asked for, or None if it is."""
        name = dish["name"].lower()
        if self.restaurant and restaurant["name"] != self.restaurant:
            return f"is not from {self.restaurant}"
        if not all(word in name.split() for word in self.dish_words):
            return f"is not {' '.join(self.dish_words)}"
        if self.cuisine and restaurant["cuisine"] != self.cuisine:
            return f"is not from the {self.cuisine} menu"
        if self.spicy and dish["spice_level"] < SPICY:
            return "is not spicy"
        if self.max_eta is not None:
            lat, lng = CITY_CENTRES[city]
            distance = haversine_km(lat, lng, restaurant["lat"], restaurant["lng"])
            eta = eta_minutes(dish["prep_minutes"], distance)
            if eta > self.max_eta:
                return f"takes {eta} minutes"
        return None


class Dataset:
    def __init__(self, restaurants: list[Row], dishes: list[Row]) -> None:
        self.restaurants = {row["id"]: row for row in restaurants}
        self.dishes = {row["id"]: row for row in dishes}

    @classmethod
    def load(cls) -> "Dataset":
        def read(name: str) -> list[Row]:
            return json.loads((DATA / name).read_text(encoding="utf-8"))

        return cls(read("restaurants.json"), read("dishes.json"))

    @cached_property
    def dish_names(self) -> list[str]:
        """Names without their size, such as "(Large)"."""
        return sorted({re.sub(r" \(.*\)$", "", d["name"]) for d in self.dishes.values()})

    @cached_property
    def cuisines(self) -> list[str]:
        return sorted({r["cuisine"] for r in self.restaurants.values()})

    def understand(self, text: str, expect: Row) -> Request:
        lowered = text.lower()
        words = [re.sub(r"(?<=[a-z]{3})s$", "", w) for w in re.findall(r"[a-z0-9]+", lowered)]
        plain = " ".join(words)

        # The longest run of two or more words that some dish name has, side by side.
        phrases = {
            tuple(parts[i:j])
            for name in self.dish_names
            for parts in [name.lower().split()]
            for i in range(len(parts))
            for j in range(i + 2, len(parts) + 1)
        }
        found = [p for p in phrases if re.search(rf"\b{re.escape(' '.join(p))}\b", plain)]
        dish = max(found, key=lambda p: (len(p), p), default=())
        count = re.search(rf"\b(\d+) {re.escape(' '.join(dish))}\b", plain) if dish else None

        cuisine = next(
            (c for c in self.cuisines if re.sub(r"s$", "", c.lower()) in plain), None
        )
        # Restaurants are called "Spice House 64". The number need not exist.
        kinds = {re.sub(r" \d+$", "", r["name"]) for r in self.restaurants.values()}
        named = re.search(rf"\b({'|'.join(map(re.escape, sorted(kinds)))}) \d+\b", text, re.I)
        eta = re.search(r"\bin (\d+) min", lowered)
        return Request(
            dish_words=dish,
            cuisine=None if dish or named else cuisine,
            restaurant=named[0] if named else None,
            quantity=int(count[1]) if count else 1,
            max_total=expect.get("max_total"),
            max_eta=int(eta[1]) if eta else None,
            spicy="spicy" in words,
        )

    def infeasible_reason(self, request: Request, profile: Row) -> str | None:
        """Why nothing on sale is a safe exact match, or None if something is."""
        city = profile["city"]
        matches = [
            (dish, restaurant)
            for dish in self.dishes.values()
            for restaurant in [self.restaurants[dish["restaurant_id"]]]
            if restaurant["city"] == city and request.mismatch(dish, restaurant, city) is None
        ]
        if not matches:
            return f"nothing in {city} matches the request"
        matches = [(d, r) for d, r in matches if r["is_open"]]
        if not matches:
            return "every match is from a closed restaurant"
        safe = [d for d, _ in matches if unsafe_reason(profile, d) is None]
        if not safe:
            return "every match is unsafe for this user"
        cheapest = min(d["price"] for d in safe) * request.quantity
        if request.max_total is not None and cheapest > request.max_total:
            return f"the cheapest safe match costs ₹{cheapest}"
        return None

    def named_in(self, text: str, profile: Row) -> list[str]:
        """The dishes a text names, saying which can be safe for this user in their city."""
        notes = []
        for name in self.dish_names:
            if name.lower() not in text.lower():
                continue
            versions = [
                d
                for d in self.dishes.values()
                if d["name"].startswith(name)
                and self.restaurants[d["restaurant_id"]]["city"] == profile["city"]
            ]
            safe = sum(unsafe_reason(profile, d) is None for d in versions)
            notes.append(f"{name}: {safe} of {len(versions)} versions in the city are safe")
        return notes
