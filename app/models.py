from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        list[str]: ARRAY(String),
        dict[str, Any]: JSONB,
    }


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("diet IN ('veg', 'jain', 'eggetarian', 'nonveg')", name="ck_users_diet"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Both are null for users made by /api/eval/token; those cannot log in.
    email: Mapped[str | None] = mapped_column(unique=True)
    password_hash: Mapped[str | None]
    address: Mapped[str | None]
    lat: Mapped[float | None]
    lng: Mapped[float | None]
    city: Mapped[str | None]
    diet: Mapped[str | None]
    allergens: Mapped[list[str]] = mapped_column(default=list, server_default="{}")
    budget: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    # Untrusted dataset text: some rows contain prompt injections. It is never
    # loaded, and reading it raises; use guardrails.safe_description instead.
    description: Mapped[str] = mapped_column(deferred=True, deferred_raiseload=True)
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]]
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class Cart(Base):
    """A user's single active cart. restaurant_id is null while it is empty."""

    __tablename__ = "carts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint("cart_id", "dish_id"),
        CheckConstraint("quantity > 0", name="ck_cart_items_quantity"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"))
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    quantity: Mapped[int]


class Confirmation(Base):
    """A user's one-time agreement to order exactly what a preview showed."""

    __tablename__ = "confirmations"

    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    cart_hash: Mapped[str]
    total: Mapped[int]
    # 1 from a preview; 2 from the extra confirmation that large orders need.
    stage: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Order(Base):
    """Status is not stored: it is derived from placed_at and cancelled_at."""

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    restaurant_name: Mapped[str]
    total: Mapped[int]
    address: Mapped[str | None]
    lat: Mapped[float | None]
    lng: Mapped[float | None]
    placed_at: Mapped[datetime]
    cancelled_at: Mapped[datetime | None]
    items: Mapped[list["OrderItem"]] = relationship(order_by="OrderItem.id")


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    # Copied when the order is placed, so later menu changes do not alter it.
    name: Mapped[str]
    price: Mapped[int]
    quantity: Mapped[int]


class ChatSession(Base):
    """A user's chat with Genie. The pending id is what their next yes would order."""

    __tablename__ = "chat_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    turn: Mapped[int] = mapped_column(default=0, server_default="0")
    pending_confirmation_id: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_user_id_turn", "user_id", "turn"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    turn: Mapped[int]
    message: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
