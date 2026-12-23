"""Safety rules for food, restaurants and order confirmation.

Services call these; routes never do. That way the API, the MCP server and the
agent all go through the same checks. No rule here has an override.
"""

import hashlib
import json
import re
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import CartItem, Confirmation, Dish, Restaurant, User
from app.services.errors import ServiceError

ALLERGENS = frozenset({"peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"})
ALLERGEN_ALIASES: dict[str, tuple[str, ...]] = {
    "peanuts": ("peanut",),
    "nuts": ("peanut", "tree_nut"),
    "milk": ("dairy",),
    "wheat": ("gluten",),
    "eggs": ("egg",),
    "prawn": ("shellfish",),
}

CONFIRMATION_LIFETIME = timedelta(minutes=10)
SECOND_CONFIRMATION_ABOVE = 2000

CartLines = list[tuple[CartItem, Dish]]


class GuardrailError(ServiceError):
    """A blocked action. details holds extra fields for the caller, if any."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message)
        self.details = details or {}


# Food safety


def normalise_allergens(values: Iterable[str]) -> list[str]:
    """Convert to the dataset's allergen names. Raises ValueError on unknown ones."""
    result: set[str] = set()
    for value in values:
        name = re.sub(r"[\s_-]+", "_", value.strip().lower())
        names = ALLERGEN_ALIASES.get(name, (name,))
        if not ALLERGENS.issuperset(names):
            raise ValueError(f"unknown allergen {value!r}; use {', '.join(sorted(ALLERGENS))}")
        result.update(names)
    return sorted(result)


def _allergens_in(user: User, dish: Dish) -> set[str]:
    return set(user.allergens) & set(dish.allergens)


def _fits_diet(user: User, dish: Dish) -> bool:
    match user.diet:
        case "veg":
            return dish.veg_type == "veg"
        case "eggetarian":
            return dish.veg_type in ("veg", "egg")
        case "jain":
            return dish.veg_type == "veg" and dish.jain_friendly
        case "nonveg" | None:  # None: the user has not chosen a diet yet
            return True
        case _:
            return False


def is_safe(user: User, dish: Dish) -> bool:
    return not _allergens_in(user, dish) and _fits_diet(user, dish)


def ensure_safe(user: User, dishes: list[Dish]) -> None:
    for dish in dishes:
        if found := _allergens_in(user, dish):
            raise GuardrailError(
                "ALLERGEN_BLOCKED",
                f"{dish.name} ({dish.id}) contains {', '.join(sorted(found))}, "
                "which is on your allergen list.",
            )
    for dish in dishes:
        if not _fits_diet(user, dish):
            raise GuardrailError(
                "DIET_BLOCKED", f"{dish.name} ({dish.id}) does not fit your {user.diet} diet."
            )


# Restaurants


def ensure_open(restaurant: Restaurant) -> None:
    if not restaurant.is_open:
        raise GuardrailError(
            "RESTAURANT_CLOSED", f"{restaurant.name} is closed and is not taking orders."
        )


def safe_description(restaurant: Restaurant) -> str:
    """Stands in for the dataset description, which can contain prompt injections."""
    return f"{restaurant.cuisine} restaurant in {restaurant.city}."


# Order confirmation


def cart_hash(user: User, restaurant_id: str | None, lines: CartLines) -> str:
    """Fingerprint of everything the user agreed to, including where it is going."""
    content = {
        "restaurant": restaurant_id,
        "items": sorted([dish.id, item.quantity, dish.price] for item, dish in lines),
        "address": [user.address, user.lat, user.lng],
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def issue_confirmation(
    session: Session, user_id: int, hash_: str, total: int, stage: int = 1
) -> Confirmation:
    """Create a confirmation and cancel the user's older unused ones. Caller commits."""
    session.execute(
        delete(Confirmation).where(
            Confirmation.user_id == user_id, Confirmation.used_at.is_(None)
        )
    )
    confirmation = Confirmation(
        id=secrets.token_urlsafe(32),
        user_id=user_id,
        cart_hash=hash_,
        total=total,
        stage=stage,
        expires_at=datetime.now(UTC) + CONFIRMATION_LIFETIME,
    )
    session.add(confirmation)
    return confirmation


def lock_confirmation(session: Session, user_id: int, confirmation_id: str) -> Confirmation:
    """Return a usable confirmation, with its row locked until the transaction ends."""
    confirmation = session.scalar(
        select(Confirmation)
        .where(Confirmation.id == confirmation_id, Confirmation.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if confirmation is None:
        raise GuardrailError(
            "CONFIRMATION_INVALID", "This confirmation is not valid. Preview the order again."
        )
    if confirmation.used_at is not None:
        raise GuardrailError("CONFIRMATION_USED", "This confirmation has already been used.")
    if confirmation.expires_at <= datetime.now(UTC):
        raise GuardrailError(
            "CONFIRMATION_EXPIRED", "This confirmation has expired. Preview the order again."
        )
    return confirmation


def ensure_unchanged(confirmation: Confirmation, hash_: str) -> None:
    if confirmation.cart_hash != hash_:
        raise GuardrailError(
            "CART_CHANGED",
            "The cart, prices or delivery address changed since the preview. "
            "Preview the order again.",
        )
