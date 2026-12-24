"""What the MCP tools return. FastMCP publishes these as output schemas."""

from typing import Literal

from pydantic import BaseModel, Field

OrderStatus = Literal[
    "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
]


class Dish(BaseModel):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int | None = Field(description="Null if the user has no saved location")


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    distance_km: float | None
    dishes: list[Dish]


class SearchResults(BaseModel):
    restaurants: list[Restaurant]
    total_restaurants: int = Field(description="Restaurants that matched, before the limit")
    hidden_count: int = Field(description="Matching dishes left out as unsafe for the user")


class Menu(Restaurant):
    hidden_count: int = Field(description="Dishes left out as unsafe for the user")


class LineItem(BaseModel):
    dish_id: str
    name: str
    price: int
    quantity: int
    line_total: int


class RestaurantRef(BaseModel):
    id: str
    name: str


class CartRestaurant(RestaurantRef):
    is_open: bool


class Cart(BaseModel):
    restaurant: CartRestaurant | None = Field(description="Null while the cart is empty")
    items: list[LineItem]
    total: int


class OrderPreview(BaseModel):
    restaurant: RestaurantRef
    items: list[LineItem]
    total: int
    eta_minutes: int
    address: str | None = Field(description="Delivery address from the user's profile")
    lat: float
    lng: float
    confirmation_id: str = Field(description="One-time id for place_order")
    expires_at: str


class PlaceOrderResult(BaseModel):
    status: Literal["placed", "needs_second_confirmation"]
    order_id: int | None = Field(description="Null unless the order was placed")
    total: int
    confirmation_id: str | None = Field(
        description="New one-time id to use once the user has confirmed again"
    )
    expires_at: str | None = Field(description="When confirmation_id expires")
    message: str


class OrderDetails(BaseModel):
    order_id: int
    status: OrderStatus
    restaurant: RestaurantRef
    items: list[LineItem]
    total: int
    address: str | None
    lat: float | None
    lng: float | None
    placed_at: str
    cancelled_at: str | None
