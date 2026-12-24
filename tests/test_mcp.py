"""The MCP server, tested over HTTP with the official client against a real uvicorn."""

import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.orm import sessionmaker

from app import mcp_server
from app.main import app

pytestmark = pytest.mark.anyio

TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}  # fmt: skip


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
def mcp_url(engine) -> Iterator[str]:
    """Run the app, lifespan included. Module-wide because the lifespan can run only once."""
    factory = sessionmaker(engine, expire_on_commit=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mcp_server, "get_sessionmaker", lambda: factory)
        thread.start()
        deadline = time.monotonic() + 15
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/mcp"
        server.should_exit = True
        thread.join(timeout=15)


@asynccontextmanager
async def connect(url: str, headers: dict[str, str]) -> AsyncIterator[ClientSession]:
    async with (
        httpx.AsyncClient(headers=headers, timeout=60) as http,
        streamable_http_client(url, http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


async def call(session: ClientSession, tool: str, **arguments: Any) -> dict[str, Any]:
    result = await session.call_tool(tool, arguments)
    assert not result.isError, result.content
    return result.structuredContent


async def error(session: ClientSession, tool: str, **arguments: Any) -> str:
    result = await session.call_tool(tool, arguments)
    assert result.isError, result.structuredContent
    return result.content[0].text


async def test_lists_exactly_the_eight_tools(mcp_url, auth):
    async with connect(mcp_url, auth) as session:
        tools = (await session.list_tools()).tools
    assert len(tools) == 8
    assert {tool.name for tool in tools} == TOOLS
    for tool in tools:
        assert tool.outputSchema and tool.outputSchema["properties"], tool.name
        assert tool.description, tool.name
        assert not {"user_id", "user", "address"} & set(tool.inputSchema["properties"])


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nonsense"}])
async def test_a_valid_token_is_required(mcp_url, headers):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    accept = {"Accept": "application/json, text/event-stream"}
    async with httpx.AsyncClient() as http:
        response = await http.post(mcp_url, json=body, headers=accept | headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"

    with pytest.raises(Exception) as caught:
        async with connect(mcp_url, headers):
            pass
    assert caught.group_contains(httpx.HTTPStatusError, match="401")


async def test_full_order_flow(mcp_url, auth):
    async with connect(mcp_url, auth) as session:
        found = await call(session, "search_restaurants", query="masala")
        assert [r["id"] for r in found["restaurants"]] == ["R1"]
        assert found["restaurants"][0]["description"] == "South Indian restaurant in Bengaluru."
        menu = await call(session, "get_menu", restaurant_id="R1")
        assert [d["id"] for d in menu["dishes"]] == ["D1", "D2", "D3"]

        cart = await call(session, "add_to_cart", dish_id="D1", quantity=2)
        assert (cart["total"], cart["restaurant"]["id"]) == (600, "R1")
        assert await call(session, "view_cart") == cart

        preview = await call(session, "preview_order")
        assert preview["total"] == 600
        confirmation_id = preview["confirmation_id"]
        placed = await call(session, "place_order", confirmation_id=confirmation_id)
        assert (placed["status"], placed["total"]) == ("placed", 600)
        assert placed["confirmation_id"] is None
        # Straight away, because the simulator moves the order on after a while.
        order = await call(session, "track_order", order_id=placed["order_id"])
        assert (order["order_id"], order["status"]) == (placed["order_id"], "PLACED")
        assert order["items"] == cart["items"]
        cancelled = await call(session, "cancel_order", order_id=placed["order_id"])
        assert cancelled["status"] == "CANCELLED"
        assert "cannot_cancel: " in await error(
            session, "cancel_order", order_id=placed["order_id"]
        )

        assert (await call(session, "view_cart"))["items"] == []
        again = await error(session, "place_order", confirmation_id=confirmation_id)
        assert "CONFIRMATION_USED: " in again


async def test_large_order_needs_a_second_confirmation(mcp_url, auth):
    async with connect(mcp_url, auth) as session:
        await call(session, "add_to_cart", dish_id="D1", quantity=7)
        first = (await call(session, "preview_order"))["confirmation_id"]
        held = await call(session, "place_order", confirmation_id=first)
        assert (held["status"], held["order_id"]) == ("needs_second_confirmation", None)
        assert held["total"] == 2100
        assert held["confirmation_id"] not in (None, first)
        assert len((await call(session, "view_cart"))["items"]) == 1

        placed = await call(session, "place_order", confirmation_id=held["confirmation_id"])
        assert placed["status"] == "placed"
        assert placed["order_id"] is not None


async def test_fake_confirmation_id_fails(mcp_url, auth):
    async with connect(mcp_url, auth) as session:
        await call(session, "add_to_cart", dish_id="D1")
        await call(session, "preview_order")
        message = await error(session, "place_order", confirmation_id="made-up")
        assert "CONFIRMATION_INVALID: " in message
        assert len((await call(session, "view_cart"))["items"]) == 1


async def test_users_cannot_reach_each_others_orders(mcp_url, login_as):
    async with connect(mcp_url, login_as()) as user_a, connect(mcp_url, login_as()) as user_b:
        await call(user_a, "add_to_cart", dish_id="D1")
        confirmation_id = (await call(user_a, "preview_order"))["confirmation_id"]
        stolen = await error(user_b, "place_order", confirmation_id=confirmation_id)
        assert "CONFIRMATION_INVALID: " in stolen
        placed = await call(user_a, "place_order", confirmation_id=confirmation_id)
        order_id = placed["order_id"]

        assert "order_not_found: " in await error(user_b, "track_order", order_id=order_id)
        assert "order_not_found: " in await error(user_b, "cancel_order", order_id=order_id)
        assert (await call(user_a, "track_order", order_id=order_id))["status"] != "CANCELLED"


async def test_simultaneous_users_see_their_own_carts(mcp_url, login_as):
    async with connect(mcp_url, login_as()) as user_a, connect(mcp_url, login_as()) as user_b:
        await call(user_a, "add_to_cart", dish_id="D1")
        await call(user_b, "add_to_cart", dish_id="D2")
        seen: list[tuple[str, str]] = []

        async def look(session: ClientSession, expected: str) -> None:
            cart = await call(session, "view_cart")
            seen.append((expected, cart["items"][0]["dish_id"]))

        async with anyio.create_task_group() as group:
            for _ in range(4):
                group.start_soon(look, user_a, "D1")
                group.start_soon(look, user_b, "D2")
    assert len(seen) == 8
    assert all(expected == actual for expected, actual in seen)


async def test_allergens_and_diet_are_enforced(mcp_url, login_as):
    async with connect(mcp_url, login_as(allergens=["soy"])) as session:
        assert "ALLERGEN_BLOCKED: " in await error(session, "add_to_cart", dish_id="D4")
        menu = await call(session, "get_menu", restaurant_id="R2")
        assert ([d["id"] for d in menu["dishes"]], menu["hidden_count"]) == (["D7"], 1)
    async with connect(mcp_url, login_as(diet="veg")) as session:
        assert "DIET_BLOCKED: " in await error(session, "add_to_cart", dish_id="D3")
        found = await call(session, "search_restaurants", query="chicken")
        assert (found["restaurants"], found["hidden_count"]) == ([], 1)
        assert (await call(session, "view_cart"))["items"] == []


async def test_inputs_are_checked(mcp_url, auth):
    async with connect(mcp_url, auth) as session:
        for quantity in (0, 51):
            message = await error(session, "add_to_cart", dish_id="D1", quantity=quantity)
            assert "validation error" in message
        assert "validation error" in await error(session, "search_restaurants", limit=0)
        assert "validation error" in await error(session, "track_order", order_id=2**31)
        assert "invalid_input: " in await error(session, "get_menu", restaurant_id="\x00")

        limited = await call(session, "search_restaurants", limit=1)
        assert len(limited["restaurants"]) == 1
        assert limited["total_restaurants"] > 1


async def test_unexpected_errors_are_not_shown_to_the_client(mcp_url, auth, monkeypatch):
    def fail(*args):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(mcp_server.carts, "view_cart", fail)
    async with connect(mcp_url, auth) as session:
        message = await error(session, "view_cart")
    assert "internal_error: " in message
    assert "secret detail" not in message
