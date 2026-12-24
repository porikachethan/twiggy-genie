"""Accounts, tokens and profiles."""

from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import User
from app.schemas import EvalTokenRequest, LoginRequest, ProfileUpdate, SignupRequest
from app.services.errors import Conflict, Unauthorized
from app.services.geo import CITY_CENTRES

JWT_ALGORITHM = "HS256"
TOKEN_LIFETIME = timedelta(days=7)

_hasher = PasswordHasher()


@lru_cache
def _dummy_hash() -> str:
    return _hasher.hash("not-a-real-password")


def _issue_token(user_id: int) -> str:
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "iat": now, "exp": now + TOKEN_LIFETIME}
    return jwt.encode(claims, get_settings().jwt_secret, algorithm=JWT_ALGORITHM)


def get_user(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise Unauthorized("invalid_token", "This account no longer exists.")
    return user


def lock_user(session: Session, user_id: int) -> User:
    """Return the user's latest saved profile, which cannot change until commit."""
    user = session.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise Unauthorized("invalid_token", "This account no longer exists.")
    return user


def read_token(token: str) -> int:
    """Return the user id in a valid token, without checking that the user exists."""
    try:
        claims = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "exp"]},
        )
        return int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise Unauthorized("invalid_token", "The token is invalid or has expired.") from None


def authenticate(session: Session, token: str) -> int:
    """Return the id of the user a token belongs to."""
    return get_user(session, read_token(token)).id


def signup(session: Session, data: SignupRequest) -> str:
    user = User(email=data.email, password_hash=_hasher.hash(data.password))
    session.add(user)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise Conflict("email_taken", "An account with this email already exists.") from None
    return _issue_token(user.id)


def login(session: Session, data: LoginRequest) -> str:
    user = session.scalar(select(User).where(User.email == data.email))
    # Always verify something, so response time does not reveal which emails exist.
    stored = user.password_hash if user and user.password_hash else _dummy_hash()
    try:
        _hasher.verify(stored, data.password)
        verified = True
    except (VerificationError, InvalidHashError):
        verified = False
    if user is None or not user.password_hash or not verified:
        raise Unauthorized("invalid_credentials", "Incorrect email or password.")
    return _issue_token(user.id)


def create_eval_token(session: Session, data: EvalTokenRequest) -> str:
    lat, lng = CITY_CENTRES[data.city]
    user = User(
        diet=data.diet,
        allergens=data.allergens or [],
        city=data.city,
        budget=data.budget,
        lat=lat,
        lng=lng,
    )
    session.add(user)
    session.commit()
    return _issue_token(user.id)


def _profile(user: User) -> dict[str, Any]:
    return {
        "address": user.address,
        "lat": user.lat,
        "lng": user.lng,
        "city": user.city,
        "diet": user.diet,
        "allergens": user.allergens,
        "budget": user.budget,
    }


def get_profile(session: Session, user_id: int) -> dict[str, Any]:
    return _profile(get_user(session, user_id))


def update_profile(session: Session, user_id: int, data: ProfileUpdate) -> dict[str, Any]:
    user = get_user(session, user_id)
    changes = data.model_dump(exclude_unset=True)
    if "allergens" in changes:
        changes["allergens"] = changes["allergens"] or []
    city_changed = "city" in changes and changes["city"] != user.city
    for name, value in changes.items():
        setattr(user, name, value)
    # Delivery times need coordinates, and old ones are wrong after a move, so
    # fall back to the city centre when a new city arrives without its own.
    if user.city and (user.lat is None or (city_changed and data.lat is None)):
        user.lat, user.lng = CITY_CENTRES[user.city]
    session.commit()
    return _profile(user)
