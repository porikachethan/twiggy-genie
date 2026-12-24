"""Restaurant search and menus."""

from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models import Dish, Restaurant, User
from app.schemas import SearchFilters
from app.services import guardrails
from app.services.errors import InvalidRequest, NotFound
from app.services.geo import eta_minutes, haversine_km
from app.services.users import get_user


def _distance_km(user: User, restaurant: Restaurant) -> float | None:
    if user.lat is None or user.lng is None:
        return None
    return haversine_km(user.lat, user.lng, restaurant.lat, restaurant.lng)


def _restaurant(restaurant: Restaurant, distance: float | None) -> dict[str, Any]:
    return {
        "id": restaurant.id,
        "name": restaurant.name,
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "description": guardrails.safe_description(restaurant),
        "lat": restaurant.lat,
        "lng": restaurant.lng,
        "rating": restaurant.rating,
        "open_hours": restaurant.open_hours,
        "is_open": restaurant.is_open,
        "price_band": restaurant.price_band,
        "distance_km": None if distance is None else round(distance, 2),
    }


def _dish(dish: Dish, distance: float | None) -> dict[str, Any]:
    return {
        "id": dish.id,
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": dish.allergens,
        "price": dish.price,
        "prep_minutes": dish.prep_minutes,
        "rating": dish.rating,
        "eta_minutes": None if distance is None else eta_minutes(dish.prep_minutes, distance),
    }


def search_restaurants(
    session: Session, user_id: int, filters: SearchFilters
) -> dict[str, Any]:
    """Restaurants in the user's city, each with the dishes that pass every dish filter.

    cuisine and min_rating apply to the restaurant; veg, max_price, max_eta,
    min_spice and q apply to the dish. Dishes that are unsafe for the user are left
    out; hidden_count says how many matched the filters. Budget is not applied.
    q finds restaurants by name when no dish, hidden or not, matches it.
    """
    user = get_user(session, user_id)
    if user.city is None:
        raise InvalidRequest("city_required", "Set your city in your profile before searching.")

    query = (
        select(Restaurant, Dish)
        .join(Dish, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == user.city)
        .order_by(Restaurant.is_open.desc(), Restaurant.rating.desc(), Restaurant.id, Dish.id)
    )
    if filters.cuisine and filters.cuisine.strip():
        # Part of the name is enough, so Indian finds both North Indian and South Indian.
        query = query.where(Restaurant.cuisine.icontains(filters.cuisine.strip(), autoescape=True))
    if filters.min_rating is not None:
        query = query.where(Restaurant.rating >= filters.min_rating)
    if filters.veg:
        query = query.where(Dish.veg_type == "veg")
    if filters.max_price is not None:
        query = query.where(Dish.price <= filters.max_price)
    if filters.min_spice is not None:
        query = query.where(Dish.spice_level >= filters.min_spice)

    words = (filters.q or "").split()
    by_dish = [Dish.name.icontains(word, autoescape=True) for word in words]
    found = _matches(session, user, filters, query.where(*by_dish))
    if words and not found["restaurants"] and not found["hidden_count"]:
        by_restaurant = [Restaurant.name.icontains(word, autoescape=True) for word in words]
        found = _matches(session, user, filters, query.where(*by_restaurant))
    return found


def _matches(
    session: Session, user: User, filters: SearchFilters, query: Select[Any]
) -> dict[str, Any]:
    """Run a search query, then apply the filters that are not in the SQL."""
    distances: dict[str, float | None] = {}
    results: dict[str, dict[str, Any]] = {}
    hidden_count = 0
    for restaurant, dish in session.execute(query):
        if restaurant.id not in distances:
            distances[restaurant.id] = _distance_km(user, restaurant)
        distance = distances[restaurant.id]
        found = _dish(dish, distance)
        if filters.max_eta is not None and (
            found["eta_minutes"] is None or found["eta_minutes"] > filters.max_eta
        ):
            continue
        if not guardrails.is_safe(user, dish):
            hidden_count += 1
            continue
        if restaurant.id not in results:
            results[restaurant.id] = _restaurant(restaurant, distance) | {"dishes": []}
        results[restaurant.id]["dishes"].append(found)
    return {"restaurants": list(results.values()), "hidden_count": hidden_count}


def get_menu(session: Session, user_id: int, restaurant_id: str) -> dict[str, Any]:
    user = get_user(session, user_id)
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise NotFound("restaurant_not_found", "No restaurant has that id.")
    distance = _distance_km(user, restaurant)
    dishes = session.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)
    ).all()
    safe = [dish for dish in dishes if guardrails.is_safe(user, dish)]
    return _restaurant(restaurant, distance) | {
        "dishes": [_dish(dish, distance) for dish in safe],
        "hidden_count": len(dishes) - len(safe),
    }
