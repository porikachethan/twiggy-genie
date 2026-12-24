"""The tools Genie can use: our own MCP server's, plus two local cart tools."""

import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import jsonschema
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.agent.llm import BadToolCall, ToolCall
from app.config import get_settings
from app.db import in_session
from app.schemas import RemoveFromCart, SetCartQuantity
from app.services import carts
from app.services.errors import ServiceError

# Never offered to the model. Only the confirmation gate in genie.py calls it.
PLACE_ORDER = "place_order"

MAX_RESULTS = 5
MAX_DISHES_PER_RESULT = 3
MAX_MENU_DISHES = 8

LOCAL_TOOLS = {
    "set_cart_quantity": (
        SetCartQuantity,
        "Change how many of a dish are in the cart. Use this for a dish that is already there.",
    ),
    "remove_from_cart": (RemoveFromCart, "Take a dish out of the cart completely."),
}
CART_TOOLS = {"add_to_cart", "view_cart", *LOCAL_TOOLS}


@dataclass(frozen=True)
class Result:
    ok: bool
    data: dict[str, Any]  # What the tool returned, or {"code": ..., "message": ...}.


def _groq_tool(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": _untitled(parameters),
        },
    }


def _untitled(schema: Any) -> Any:
    """Drop the titles pydantic adds to schemas. They only repeat names and cost tokens."""
    if isinstance(schema, dict):
        return {
            key: _untitled(value)
            for key, value in schema.items()
            if not (key == "title" and isinstance(value, str))
        }
    return [_untitled(value) for value in schema] if isinstance(schema, list) else schema


@asynccontextmanager
async def open_toolbox(user_id: int, token: str) -> AsyncIterator["Toolbox"]:
    """Connect to /mcp as the user and load its tools."""
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        httpx.AsyncClient(headers=headers, timeout=60) as http,
        streamable_http_client(get_settings().mcp_url, http_client=http) as (read, write, _),
        ClientSession(read, write, read_timeout_seconds=timedelta(seconds=60)) as mcp,
    ):
        await mcp.initialize()
        listed = (await mcp.list_tools()).tools
        offered = [
            _groq_tool(tool.name, tool.description or "", tool.inputSchema)
            for tool in listed
            if tool.name != PLACE_ORDER
        ]
        offered += [
            _groq_tool(name, description, model.model_json_schema())
            for name, (model, description) in LOCAL_TOOLS.items()
        ]
        yield Toolbox(user_id, mcp, offered)


class Toolbox:
    def __init__(self, user_id: int, mcp: ClientSession, offered: list[dict[str, Any]]) -> None:
        self.offered = offered
        self._user_id = user_id
        self._mcp = mcp
        self._parameters = {
            tool["function"]["name"]: tool["function"]["parameters"] for tool in offered
        }

    def parse(self, call: ToolCall) -> dict[str, Any]:
        """Check a tool call from the model and return its arguments."""
        if call.name not in self._parameters:
            raise BadToolCall(f"There is no tool called {call.name!r}.")
        try:
            arguments = json.loads(call.arguments or "{}")
        except ValueError as error:
            raise BadToolCall(f"The arguments for {call.name} are not valid JSON.") from error
        if isinstance(arguments, dict):
            # Models often send null for an optional argument they mean to leave out.
            arguments = {name: value for name, value in arguments.items() if value is not None}
        try:
            jsonschema.validate(arguments, self._parameters[call.name])
        except jsonschema.ValidationError as error:
            raise BadToolCall(f"Bad arguments for {call.name}: {error.message}") from error
        return arguments

    async def run(self, name: str, arguments: dict[str, Any]) -> Result:
        if name in LOCAL_TOOLS:
            return await self._run_local(name, arguments)
        result = await self._mcp.call_tool(name, arguments)
        if result.isError:
            return Result(False, _parse_error(result.content[0].text if result.content else ""))
        return Result(True, result.structuredContent or {})

    async def _run_local(self, name: str, arguments: dict[str, Any]) -> Result:
        service = carts.update_item if name == "set_cart_quantity" else carts.remove_item
        model, _ = LOCAL_TOOLS[name]
        values = model(**arguments).model_dump().values()  # In the service's argument order.
        try:
            return Result(True, await in_session(service, self._user_id, *values))
        except ServiceError as error:
            return Result(False, {"code": error.code, "message": error.message})


def _parse_error(text: str) -> dict[str, Any]:
    text = re.sub(r"^Error executing tool \w+: ", "", text)
    if match := re.fullmatch(r"(\w+): (.*)", text, re.DOTALL):
        return {"code": match[1], "message": match[2]}
    return {"code": "tool_error", "message": text}


# What the model sees of each result: only the fields it needs.


def _pick(source: dict[str, Any], *names: str) -> dict[str, Any]:
    return {name: source[name] for name in names if source.get(name) is not None}


def _dishes(dishes: list[dict[str, Any]], limit: int) -> dict[str, Any]:
    best = sorted(dishes, key=lambda dish: -dish["rating"])[:limit]
    fields = ("id", "name", "price", "veg_type", "spice_level", "allergens", "rating")
    shown: dict[str, Any] = {"dishes": [_pick(d, *fields, "eta_minutes") for d in best]}
    if len(dishes) > limit:
        more = len(dishes) - limit
        shown["not_shown"] = f"{more} more dishes. Search by dish name to find one of them."
    return shown


def _items(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [_pick(item, "dish_id", "name", "price", "quantity") for item in data["items"]]


def for_model(name: str, result: Result) -> dict[str, Any]:
    data = result.data
    if not result.ok:
        return {"error": data}
    if name == "search_restaurants":
        shown = data["restaurants"][:MAX_RESULTS]
        return {
            "restaurants": [
                _pick(r, "id", "name", "cuisine", "rating", "is_open")
                | _dishes(r["dishes"], MAX_DISHES_PER_RESULT)
                for r in shown
            ],
            "restaurants_not_shown": data["total_restaurants"] - len(shown),
            "unsafe_dishes_hidden": data["hidden_count"],
        }
    if name == "get_menu":
        return (
            _pick(data, "id", "name", "cuisine", "rating", "is_open")
            | _dishes(data["dishes"], MAX_MENU_DISHES)
            | {"unsafe_dishes_hidden": data["hidden_count"]}
        )
    if name in CART_TOOLS:
        restaurant = data["restaurant"] and data["restaurant"]["name"]
        return {"restaurant": restaurant, "items": _items(data), "total": data["total"]}
    if name == "preview_order":
        return {
            "restaurant": data["restaurant"]["name"],
            "items": _items(data),
            **_pick(data, "total", "eta_minutes"),
        }
    if name in ("track_order", "cancel_order"):
        return {
            **_pick(data, "order_id", "status", "total"),
            "restaurant": data["restaurant"]["name"],
            "items": _items(data),
        }
    # A tool added to the MCP server later. Never pass on a confirmation id.
    return {key: value for key, value in data.items() if key != "confirmation_id"}
