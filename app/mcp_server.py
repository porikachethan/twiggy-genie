import logging
import os
from collections.abc import Callable
from contextvars import ContextVar
from typing import Annotated, Any

import anyio.to_thread
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse

from app import mcp_models as models
from app.db import get_sessionmaker
from app.schemas import QUERY_HELP, Quantity, SearchFilters
from app.services import carts, catalog, orders, users
from app.services.auth import verify_token  # returns user id or None
from app.services.errors import ServiceError
from app.services.guardrails import GuardrailError

logger = logging.getLogger(__name__)

current_user_id: ContextVar = ContextVar("current_user_id")

hosts = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost:*,127.0.0.1:*").split(",")]
mcp = FastMCP(
    "twiggy", stateless_http=True, json_response=True, streamable_http_path="/mcp",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts,
        allowed_origins=[f"{s}://{h}" for h in hosts for s in ("http", "https")]))

class BearerAuth:
    def __init__(self, app): self.app = app
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].rstrip("/") != "/mcp":
            return await self.app(scope, receive, send)
        auth = dict(scope["headers"]).get(b"authorization", b"").decode()
        uid = verify_token(auth[7:]) if auth[:7].lower() == "bearer " else None
        if not uid:
            r = JSONResponse({"error": "unauthorized"}, 401, headers={"WWW-Authenticate": "Bearer"})
            return await r(scope, receive, send)
        tok = current_user_id.set(uid)
        try: await self.app(scope, receive, send)
        finally: current_user_id.reset(tok)


RestaurantId = Annotated[
    str, Field(min_length=1, max_length=20, description="Restaurant id from search_restaurants")
]
DishId = Annotated[
    str,
    Field(min_length=1, max_length=20, description="Dish id from search_restaurants or get_menu"),
]
OrderId = Annotated[int, Field(ge=1, le=2**31 - 1, description="Order id from place_order")]


async def _call(service: Callable[..., Any], *args: Any) -> Any:
    """Run service(session, user_id, *args) in a thread, with its own DB session."""
    user_id = current_user_id.get()

    def work() -> Any:
        with get_sessionmaker()() as session:
            users.get_user(session, user_id)  # BearerAuth does not check the account exists.
            return service(session, user_id, *args)

    try:
        return await anyio.to_thread.run_sync(work)
    except ServiceError as error:
        raise ToolError(f"{error.code}: {error.message}") from error
    except DataError as error:
        # Values Postgres cannot store or compare, such as NUL bytes in text.
        raise ToolError("invalid_input: Invalid value in request.") from error
    except Exception as error:
        # FastMCP would send the exception text, which can include SQL, to the client.
        logger.exception("MCP tool failed")
        raise ToolError("internal_error: Something went wrong. Try again later.") from error


CUISINE_HELP = (
    "Only if the user names a cuisine. One of: "
    "Biryani, Chinese, Desserts, Healthy, North Indian, Seafood, South Indian, Street Food"
)


@mcp.tool()
async def search_restaurants(
    query: Annotated[
        str | None, Field(max_length=100, description=QUERY_HELP)
    ] = None,
    cuisine: Annotated[
        str | None, Field(max_length=100, description=CUISINE_HELP)
    ] = None,
    veg: Annotated[bool | None, Field(description="True for veg dishes only")] = None,
    max_price: Annotated[int | None, Field(ge=0, description="Highest dish price")] = None,
    min_rating: Annotated[
        float | None, Field(ge=0, le=5, description="Lowest restaurant rating")
    ] = None,
    max_eta: Annotated[
        int | None, Field(ge=0, description="Longest delivery time in minutes")
    ] = None,
    min_spice: Annotated[
        int | None, Field(ge=0, le=5, description="Lowest dish spice level")
    ] = None,
    limit: Annotated[int, Field(ge=1, le=50, description="Most restaurants to return")] = 10,
) -> models.SearchResults:
    """Find dishes, grouped by restaurant, in the user's city.

    Use this first when the user wants food and has not picked a restaurant.
    Dishes that break the user's diet or allergies are already left out.
    """
    filters = SearchFilters(
        q=query,
        cuisine=cuisine,
        veg=bool(veg),
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        min_spice=min_spice,
    )
    found = await _call(catalog.search_restaurants, filters)
    return models.SearchResults(
        restaurants=found["restaurants"][:limit],
        total_restaurants=len(found["restaurants"]),
        hidden_count=found["hidden_count"],
    )


@mcp.tool()
async def get_menu(restaurant_id: RestaurantId) -> models.Menu:
    """Get every dish at one restaurant that is safe for the user.

    Use this when the user has picked a restaurant and wants to see what it serves.
    """
    return models.Menu(**await _call(catalog.get_menu, restaurant_id))


@mcp.tool()
async def add_to_cart(dish_id: DishId, quantity: Quantity = 1) -> models.Cart:
    """Add a dish to the cart. Adding it again increases its quantity.

    Use this when the user chooses a dish. A cart holds one restaurant's dishes at a time.
    """
    return models.Cart(**await _call(carts.add_item, dish_id, quantity))


@mcp.tool()
async def view_cart() -> models.Cart:
    """Show what is in the cart and its total.

    Use this when the user asks about their cart. To start checkout, use preview_order.
    """
    return models.Cart(**await _call(carts.view_cart))


@mcp.tool()
async def preview_order() -> models.OrderPreview:
    """Check the cart and get the final total, address, ETA and a confirmation_id.

    Use this when the user is ready to order, then show them the result and ask them
    to confirm. It does not place the order. A new preview cancels earlier ones.
    """
    return models.OrderPreview(**await _call(orders.preview_order))


def _place_order(session: Session, user_id: int, confirmation_id: str) -> models.PlaceOrderResult:
    try:
        order = orders.place_order(session, user_id, confirmation_id)
    except GuardrailError as error:
        if error.code != "NEEDS_SECOND_CONFIRMATION":
            raise
        return models.PlaceOrderResult(
            status="needs_second_confirmation",
            order_id=None,
            message=error.message,
            **error.details,
        )
    return models.PlaceOrderResult(
        status="placed",
        order_id=order["id"],
        total=order["total"],
        confirmation_id=None,
        expires_at=None,
        message="The order has been placed.",
    )


@mcp.tool()
async def place_order(
    confirmation_id: Annotated[
        str,
        Field(
            min_length=1,
            max_length=100,
            description="Id from preview_order, or from a needs_second_confirmation result",
        ),
    ],
) -> models.PlaceOrderResult:
    """Place the previewed order. Use this only after the user has agreed to the preview.

    If status is needs_second_confirmation, nothing was ordered: tell the user the
    total, ask them again, and only if they agree call this with the new confirmation_id.
    """
    return await _call(_place_order, confirmation_id)


def _order_details(order: dict[str, Any]) -> models.OrderDetails:
    return models.OrderDetails(order_id=order["id"], **order)


@mcp.tool()
async def track_order(order_id: OrderId) -> models.OrderDetails:
    """Get an order's current status and details.

    Use this when the user asks where their order is or what was in it.
    """
    return _order_details(await _call(orders.get_order, order_id))


@mcp.tool()
async def cancel_order(order_id: OrderId) -> models.OrderDetails:
    """Cancel an order. This cannot be undone.

    Use this only when the user asks to cancel. It works while the order is PLACED or
    ACCEPTED.
    """
    return _order_details(await _call(orders.cancel_order, order_id))
