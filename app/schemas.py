"""Validated inputs, shared by the routes and (later) the MCP server."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.services.guardrails import normalise_allergens

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
City = Annotated[
    Literal["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"],
    BeforeValidator(lambda v: v.strip().title() if isinstance(v, str) else v),
]
Allergens = Annotated[list[str], AfterValidator(normalise_allergens)]
Budget = Annotated[int, Field(ge=0, le=1_000_000)]
Quantity = Annotated[int, Field(ge=1, le=50)]
Email = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v),
    Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SignupRequest(Input):
    email: Email
    password: str = Field(min_length=8, max_length=128, repr=False)


class LoginRequest(Input):
    email: Email
    password: str = Field(max_length=128, repr=False)


class EvalTokenRequest(BaseModel):
    diet: Diet
    city: City
    allergens: Allergens | None = None
    budget: Budget | None = None


class ProfileUpdate(Input):
    """Fields left out keep their value; null clears a field."""

    address: str | None = Field(None, max_length=500)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    city: City | None = None
    diet: Diet | None = None
    allergens: Allergens | None = None
    budget: Budget | None = None

    @model_validator(mode="after")
    def _coordinates_come_in_pairs(self) -> "ProfileUpdate":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must be sent together")
        return self


class SearchFilters(Input):
    cuisine: str | None = Field(None, max_length=100)
    veg: bool = False
    max_price: int | None = Field(None, ge=0)
    min_rating: float | None = Field(None, ge=0, le=5)
    max_eta: int | None = Field(None, ge=0)
    min_spice: int | None = Field(None, ge=0, le=5)
    q: str | None = Field(None, max_length=100, description="Words to find in the dish name")


class CartAdd(Input):
    dish_id: str = Field(max_length=20)
    quantity: Quantity = 1


class CartUpdate(Input):
    quantity: Quantity


class PlaceOrder(Input):
    confirmation_id: str = Field(max_length=100)
