"""Settings, keep-alives and request limits."""

import asyncio

import httpx
import pytest

from app import ratelimit, sse
from app.config import get_settings
from app.ratelimit import Limiter, RateLimited
from app.routes import orders as order_routes

LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.mark.parametrize(
    "env, expected",
    [
        ({}, "http://127.0.0.1:8000/mcp"),
        ({"PORT": "9000"}, "http://127.0.0.1:9000/mcp"),
        ({"PORT": "9000", "MCP_URL": "https://twiggy.test/mcp"}, "https://twiggy.test/mcp"),
    ],
)
def test_mcp_url(monkeypatch, env, expected):
    for name in ("PORT", "MCP_URL"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert get_settings.__wrapped__().mcp_url == expected


def test_connections_are_checked_before_use(engine):
    assert engine.pool._pre_ping


# Keep-alives


@pytest.mark.anyio
async def test_pings_while_a_stream_is_silent(monkeypatch):
    assert sse.PING_SECONDS == 15
    monkeypatch.setattr(sse, "PING_SECONDS", 0.05)

    async def events():
        yield "a"
        await asyncio.sleep(0.3)
        yield "b"

    response = sse.sse_response(events())
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["content-type"].startswith("text/event-stream")
    sent = [part async for part in response.body_iterator]
    # Pinging must not lose or cancel the event being waited for.
    assert (sent[0], sent[-1]) == ("a", "b")
    assert len(sent) >= 4 and set(sent[1:-1]) == {": ping\n\n"}


@pytest.mark.anyio
async def test_closing_a_stream_stops_its_source(monkeypatch):
    stopped = asyncio.Event()

    async def events():
        try:
            yield "a"
            await asyncio.sleep(60)
        finally:
            stopped.set()

    async def read():
        async for _ in sse.sse_response(events()).body_iterator:
            pass

    reader = asyncio.create_task(read())
    await asyncio.sleep(0.05)
    reader.cancel()
    await asyncio.wait_for(stopped.wait(), 5)


def test_order_stream_pings_between_statuses(server_url, auth, monkeypatch):
    monkeypatch.setattr(sse, "PING_SECONDS", 0.1)
    monkeypatch.setattr(order_routes, "POLL_SECONDS", 1)
    with httpx.Client(base_url=server_url, headers=auth, timeout=60) as http:
        http.post("/api/cart/items", json={"dish_id": "D1", "quantity": 1}).raise_for_status()
        preview = http.post("/api/orders/preview").raise_for_status().json()
        body = {"confirmation_id": preview["confirmation_id"]}
        order = http.post("/api/orders", json=body).raise_for_status().json()
        with http.stream("GET", f"/api/orders/{order['id']}/events") as stream:
            assert stream.headers["x-accel-buffering"] == "no"
            lines = stream.iter_lines()
            assert next(lines) == "event: status"
            assert ": ping" in (next(lines) for _ in range(6))


# Limits


def test_limiter_uses_a_sliding_window(monkeypatch):
    now = 100.0
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: now)
    limiter = Limiter(2, window=60)
    limiter.check("a")
    now = 130.0
    limiter.check("a")
    with pytest.raises(RateLimited) as refused:
        limiter.check("a")
    assert refused.value.retry_after == 30
    limiter.check("b")
    now = 160.0
    limiter.check("a")  # Only the first request has left the window.
    with pytest.raises(RateLimited):
        limiter.check("a")


def test_limiter_forgets_idle_keys(monkeypatch):
    now = 100.0
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: now)
    monkeypatch.setattr(ratelimit, "MAX_KEYS", 3)
    limiter = Limiter(1)
    for key in "abc":
        limiter.check(key)
    now = 200.0
    limiter.check("d")
    assert set(limiter._hits) == {"d"}


def assert_limited(response):
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"
    assert 1 <= int(response.headers["retry-after"]) <= 60


def test_chat_is_limited_per_user(client, login_as, monkeypatch):
    monkeypatch.setattr(ratelimit.CHAT, "limit", 1)
    first, second = login_as(), login_as()
    # Invalid messages, so that the model is never called.
    assert client.post("/api/chat", json={}, headers=first).status_code == 422
    assert_limited(client.post("/api/chat", json={}, headers=first))
    assert client.post("/api/chat", json={}, headers=second).status_code == 422
    assert client.get("/api/chat/history", headers=first).status_code == 200


def test_login_is_limited_per_address(client, monkeypatch):
    monkeypatch.setattr(ratelimit.LOGIN, "limit", 2)
    for email in ("a@example.com", "b@example.com"):
        body = {"email": email, "password": "wrong-password"}
        assert client.post("/api/auth/login", json=body).status_code == 401
    assert_limited(client.post("/api/auth/login", json=body))


def test_mcp_is_limited_per_user(server_url, login_as, monkeypatch):
    monkeypatch.setattr(ratelimit.MCP, "limit", 1)

    def list_tools(headers):
        return httpx.post(
            f"{server_url}/mcp", json=LIST_TOOLS, headers=MCP_HEADERS | headers, timeout=60
        )

    first, second = login_as(), login_as()
    assert list_tools(first).status_code == 200
    assert_limited(list_tools(first))
    assert list_tools(second).status_code == 200
    assert list_tools({}).status_code == 401


def test_automated_tests_have_room(client, server_url, auth):
    assert ratelimit.EVAL_TOKEN.limit >= 600
    assert ratelimit.MCP.limit >= 1200
    with httpx.Client(headers=MCP_HEADERS | auth, timeout=60) as http:
        codes = {http.post(f"{server_url}/mcp", json=LIST_TOOLS).status_code for _ in range(100)}
    assert codes == {200}
