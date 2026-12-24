"""Genie, tested over HTTP with a scripted Groq client and the real MCP server."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import groq
import httpx
import pytest
from groq.types.chat import ChatCompletionChunk
from sqlalchemy import func, select

from app.agent import llm
from app.agent.confirm import is_yes
from app.agent.prompt import system_prompt
from app.agent.tools import Result, for_model
from app.models import ChatSession, Order
from app.routes import orders as order_routes

ADD_ONE = ("add_to_cart", {"dish_id": "D1"})
PREVIEW = ("preview_order", {})


def chunk(delta: dict[str, Any], **extra: Any) -> ChatCompletionChunk:
    choices = [{"index": 0, "delta": delta, "finish_reason": None}]
    base = {"id": "c", "created": 0, "model": "m", "object": "chat.completion.chunk"}
    return ChatCompletionChunk.model_validate(base | {"choices": choices} | extra)


def groq_error(status: int, code: str, message: str = "Nope", **headers: str) -> groq.APIError:
    kind = {400: groq.BadRequestError, 429: groq.RateLimitError}[status]
    request = httpx.Request("POST", "https://groq.test")
    response = httpx.Response(status, headers=headers, request=request)
    return kind(message, response=response, body={"error": {"code": code, "message": message}})


def unparsed_output() -> groq.APIError:
    """What Groq sends in the middle of a stream when it cannot parse the model's output."""
    body = {"message": "Parsing failed.", "code": "output_parse_failed", "failed_generation": "{"}
    return groq.APIError(body["message"], httpx.Request("POST", "https://groq.test"), body=body)


@dataclass
class FakeGroq:
    """Replies from a script: text, a (tool, arguments) pair, or an exception."""

    script: list[Any] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)

    @property
    def chat(self) -> Any:
        return SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **request: Any) -> Any:
        self.requests.append(json.loads(json.dumps(request)))
        assert self.script, "the model was called more often than the test expected"
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return self.stream(step)

    async def stream(self, step: Any) -> Any:
        if isinstance(step, str):
            for word in step.split(" "):
                yield chunk({"content": word + " "})
        else:
            name, arguments = step
            text = arguments if isinstance(arguments, str) else json.dumps(arguments)
            call = {"index": 0, "id": f"call_{len(self.requests)}", "type": "function"}
            yield chunk({"tool_calls": [call | {"function": {"name": name, "arguments": ""}}]})
            for part in (text[:5], text[5:]):  # Arguments arrive in pieces.
                yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": part}}]})
        usage = {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}
        yield chunk({}, x_groq={"id": "x", "usage": usage})


@pytest.fixture
def model(monkeypatch) -> FakeGroq:
    fake = FakeGroq()
    monkeypatch.setattr(llm, "get_groq", lambda: fake)
    return fake


@dataclass
class Chat:
    url: str
    headers: dict[str, str]
    model: FakeGroq
    raw: str = ""  # Everything the browser has received.

    def say(self, text: str, *script: Any) -> list[tuple[str, dict[str, Any]]]:
        """Send a message, with the model's replies to it, and return the events."""
        self.model.script = list(script)
        events = self.post(text)
        assert not self.model.script, "the turn ended before the model was done"
        assert events[-1][0] == "done"
        return events

    def post(self, text: str) -> list[tuple[str, dict[str, Any]]]:
        response = httpx.post(
            f"{self.url}/api/chat", json={"message": text}, headers=self.headers, timeout=60
        )
        assert response.status_code == 200, response.text
        self.raw += response.text
        return parse_events(response.text)

    def history(self) -> list[dict[str, Any]]:
        response = httpx.get(f"{self.url}/api/chat/history", headers=self.headers, timeout=60)
        self.raw += response.text
        return response.json()["messages"]


def parse_events(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.split("\n\n"):
        if block.startswith("event: "):
            name, data = block.split("\n", 1)
            events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def names(events) -> list[str]:
    return [name for name, _ in events]


def data_of(events, name: str) -> dict[str, Any]:
    return next(data for found, data in events if found == name)


def text_of(events) -> str:
    return "".join(data["text"] for name, data in events if name == "token")


@pytest.fixture
def chat(server_url, auth, model) -> Chat:
    return Chat(server_url, auth, model)


@pytest.fixture
def order_count(session, user_id):
    def count() -> int:
        session.rollback()
        query = select(func.count()).select_from(Order).where(Order.user_id == user_id)
        return session.scalar(query)

    return count


@pytest.fixture
def pending(session, user_id):
    def get() -> str | None:
        session.rollback()
        return session.scalar(
            select(ChatSession.pending_confirmation_id).where(ChatSession.user_id == user_id)
        )

    return get


# is_yes


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes!", "YES please", "ok, go ahead", "yes yes", "haan bhai", "order kar do",
     "theek hai", "हाँ", "place the order.", "sure, thanks"],
)  # fmt: skip
def test_is_yes(text):
    assert is_yes(text)


@pytest.mark.parametrize(
    "text",
    ["", "no", "yes?", "yes but make it two", "yes, and add a coke", "not ok", "don't do it",
     "please", "thanks", "yesterday", "ok wait", "yes no", "nahi", "haan par do kar do",
     "is it ok"],
)  # fmt: skip
def test_is_not_yes(text):
    assert not is_yes(text)


# The confirmation gate


def test_yes_without_a_preview_orders_nothing(chat, order_count):
    chat.say("add a masala dosa", ADD_ONE, "Added.")
    events = chat.say("yes", "What would you like?")
    assert set(names(events)) == {"token", "done"}
    assert len(chat.model.requests) == 3  # The yes went to the model.
    assert order_count() == 0


def test_preview_then_yes_orders_exactly_once(chat, order_count, pending, caplog):
    caplog.set_level(logging.DEBUG)
    events = chat.say("one masala dosa please", ADD_ONE, PREVIEW)
    # The preview ends the turn: nothing is ordered, and the model is not asked again.
    assert names(events) == [
        "tool_start", "tool_end", "cart", "tool_start", "tool_end", "preview", "token", "done",
    ]  # fmt: skip
    assert data_of(events, "preview")["total"] == 300
    assert "Reply yes to order" in text_of(events)
    assert order_count() == 0
    confirmation_id = pending()
    assert confirmation_id

    events = chat.say("yes")
    assert names(events) == ["tool_start", "tool_end", "order", "cart", "token", "done"]
    assert data_of(events, "tool_end")["name"] == "place_order"
    assert data_of(events, "order")["total"] == 300
    assert order_count() == 1
    assert len(chat.model.requests) == 2  # The model was not asked about the yes.

    chat.say("yes", "Your order is already on its way.")
    assert order_count() == 1

    said = [message["content"] for message in chat.history()]
    assert len(said) == 6
    assert "Reply yes to order" in said[1]
    for place in (chat.raw, json.dumps(chat.model.requests), caplog.text):
        assert confirmation_id not in place
        assert '"confirmation_id":' not in place


def test_yes_but_make_it_two_does_not_order(chat, order_count, pending):
    chat.say("one masala dosa", ADD_ONE, PREVIEW)
    change = ("set_cart_quantity", {"dish_id": "D1", "quantity": 2})
    events = chat.say("yes but make it two", change, "Now two. Shall I check out?")
    assert data_of(events, "cart")["total"] == 600
    assert "order" not in names(events)
    assert (order_count(), pending()) == (0, None)
    # The model sees the preview's data, but not the text it could copy.
    seen = json.dumps(chat.model.requests[-1]["messages"])
    assert "preview_order" in seen
    assert "Reply yes to order" not in seen
    # The old preview is gone, so a plain yes needs a new one.
    events = chat.say("yes", PREVIEW)
    assert data_of(events, "preview")["total"] == 600
    assert order_count() == 0
    chat.say("yes")
    assert order_count() == 1


def test_above_2000_needs_two_yeses(chat, order_count, pending):
    chat.say("7 masala dosas", ("add_to_cart", {"dish_id": "D1", "quantity": 7}), PREVIEW)
    first = pending()
    events = chat.say("yes")
    assert "order" not in names(events)
    assert "2,100" in text_of(events)
    assert order_count() == 0
    second = pending()
    assert second not in (None, first)

    assert "order" in names(chat.say("yes"))
    assert order_count() == 1
    assert first not in chat.raw
    assert second not in chat.raw


def test_two_simultaneous_yeses_order_once(chat, order_count):
    chat.say("one masala dosa", ADD_ONE, PREVIEW)
    chat.model.script = ["Already done."]  # For whichever yes comes second.
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(chat.post, ["yes", "yes"]))
    assert sorted("order" in names(events) for events in results) == [False, True]
    assert order_count() == 1


def test_a_cart_changed_after_the_preview_is_not_ordered(chat, order_count):
    chat.say("one masala dosa", ADD_ONE, PREVIEW)
    changed = httpx.patch(
        f"{chat.url}/api/cart/items/D1", json={"quantity": 3}, headers=chat.headers, timeout=60
    )
    assert changed.status_code == 200
    assert "changed since the preview" in text_of(chat.say("yes"))
    assert order_count() == 0


def test_the_model_cannot_place_an_order(chat, order_count):
    call = ("place_order", {"confirmation_id": "x"})
    events = chat.say("order it now", call, call)
    assert names(events) == ["error", "done"]
    offered = [tool["function"]["name"] for tool in chat.model.requests[0]["tools"]]
    assert sorted(offered) == [
        "add_to_cart", "cancel_order", "get_menu", "preview_order", "remove_from_cart",
        "search_restaurants", "set_cart_quantity", "track_order", "view_cart",
    ]  # fmt: skip
    assert order_count() == 0


# The loop


def test_request_settings_tools_and_totals(chat):
    events = chat.say(
        "hi",
        ("search_restaurants", {"query": "masala", "limit": None}),
        ("search_restaurants", {"query": "masala " * 10}),
        "Try the Masala Dosa.",
    )
    request = chat.model.requests[0]
    assert {k: v for k, v in request.items() if k not in ("messages", "tools", "model")} == {
        "tool_choice": "auto", "temperature": 0.2, "reasoning_effort": "low",
        "include_reasoning": False, "parallel_tool_calls": False, "stream": True,
    }  # fmt: skip
    ends = [data for name, data in events if name == "tool_end"]
    assert [end["ok"] for end in ends] == [True, True]
    assert ends[0]["args"] == {"query": "masala"}
    assert len(ends[1]["args"]["query"]) == 41
    done = data_of(events, "done")
    assert (done["tool_calls"], done["tokens"]) == (2, 30)
    assert (done["input_tokens"], done["output_tokens"]) == (24, 6)
    assert done["rate_limit_ms"] == 0
    assert done["latency_ms"] > 0


def test_a_blocked_dish_is_reported_to_the_model(server_url, login_as, model):
    chat = Chat(server_url, login_as(diet="veg"), model)
    events = chat.say("chicken 65", ("add_to_cart", {"dish_id": "D3"}), "That isn't veg.")
    assert data_of(events, "tool_end")["ok"] is False
    assert "DIET_BLOCKED" in model.requests[1]["messages"][-1]["content"]


def test_remove_from_cart(chat):
    events = chat.say("add then remove", ADD_ONE, ("remove_from_cart", {"dish_id": "D1"}), "Ok.")
    assert [data["total"] for name, data in events if name == "cart"] == [300, 0]


def test_tool_calls_are_limited_to_ten(chat):
    events = chat.say("loop", *[("view_cart", {})] * 10, "I'll stop there.")
    assert names(events).count("tool_start") == 10
    choices = [request["tool_choice"] for request in chat.model.requests]
    assert choices == ["auto"] * 10 + ["none"]


def test_waits_for_retry_after_on_429(chat, monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(llm, "asyncio", SimpleNamespace(sleep=sleep))
    limited = groq_error(429, "rate_limit_exceeded", **{"retry-after": "7"})
    events = chat.say("hi", limited, limited, "Hello!")
    assert text_of(events) == "Hello! "
    assert waits == [7, 7]
    assert data_of(events, "done")["rate_limit_ms"] == 14_000

    events = chat.say("hi", limited, limited, limited)
    assert names(events) == ["error", "done"]
    assert "Nope" not in data_of(events, "error")["message"]
    # Not worth making the user wait for a daily limit.
    daily = groq_error(429, "rate_limit_exceeded", **{"retry-after": "900"})
    assert names(chat.say("hi", daily)) == ["error", "done"]
    assert waits == [7] * 4


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (groq_error(400, "tool_use_failed", "Failed to call a function"), "Failed to call"),
        (unparsed_output(), "Parsing failed"),
        (("get_menu", "{oops"), "not valid JSON"),
        (("add_to_cart", {"dish_id": "D1", "quantity": 0}), "minimum"),
    ],
    ids=["tool_use_failed", "unparsed", "bad_json", "bad_value"],
)
def test_bad_tool_calls_are_retried_once_with_the_error(chat, bad, reason):
    chat.say("hi", bad, "Hello!")
    note = chat.model.requests[1]["messages"][-1]
    assert note["role"] == "system"
    assert reason in note["content"]
    assert names(chat.say("hi", bad, bad)) == ["error", "done"]


def test_the_last_six_turns_are_kept_whole(chat):
    for number in range(1, 7):
        chat.say(f"message {number}", ("view_cart", {}), "Empty.")
    chat.say("message 7", "Bye.")
    system, *messages = chat.model.requests[-1]["messages"]
    assert system["role"] == "system"
    asked = [m["content"] for m in messages if m["role"] == "user"]
    assert asked == [f"message {number}" for number in range(2, 8)]
    roles = [m["role"] for m in messages]
    assert roles == ["user", "assistant", "tool", "assistant"] * 5 + ["user"]
    for call, result in zip(messages[1::4], messages[2::4], strict=True):
        assert call["tool_calls"][0]["id"] == result["tool_call_id"]


def test_the_model_sees_few_results_with_few_fields():
    def dishes(count):
        dish = dict(name="Dosa", price=9, veg_type="veg", spice_level=1, allergens=[],
                    rating=4.0, eta_minutes=None, prep_minutes=5, jain_friendly=False)  # fmt: skip
        return [dish | {"id": f"D{n}", "rating": n / 10} for n in range(count)]

    place = dict(id="R", name="X", cuisine="Y", rating=4.0, is_open=True, lat=1.0, lng=2.0,
                 description="Z")  # fmt: skip
    found = {
        "restaurants": [place | {"dishes": dishes(20)}] * 9,
        "total_restaurants": 12,
        "hidden_count": 3,
    }
    seen = for_model("search_restaurants", Result(True, found))
    assert (len(seen["restaurants"]), seen["restaurants_not_shown"]) == (5, 7)
    first = seen["restaurants"][0]
    assert [d["id"] for d in first["dishes"]] == ["D19", "D18", "D17"]
    assert first["not_shown"].startswith("17 more")
    assert not {"lat", "description"} & set(first)

    menu = for_model("get_menu", Result(True, place | {"dishes": dishes(20), "hidden_count": 0}))
    assert len(menu["dishes"]) == 8
    assert menu["not_shown"].startswith("12 more")
    assert "prep_minutes" not in menu["dishes"][0]


def test_system_prompt_is_short_and_has_the_profile_and_cart():
    profile = {"city": "Pune", "diet": "jain", "allergens": ["soy", "egg"], "budget": 400,
               "address": "1 MG Road", "lat": 1.0, "lng": 1.0}  # fmt: skip
    line = {"dish_id": "D1", "name": "Paneer Butter Masala", "price": 9, "quantity": 2}
    cart = {"restaurant": {"name": "Dosa Cafe"}, "items": [line] * 50, "total": 900}
    prompt = system_prompt(profile, cart)
    assert len(prompt) / 4 < 400  # About four characters to a token.
    for part in ("Pune", "jain", "soy", "400", "2 x Paneer Butter Masala (D1)", "45 more"):
        assert part in prompt
    assert "MG Road" not in prompt
    assert "Cart: empty" in system_prompt(profile, {"items": []})


# The API


def test_chats_are_private_to_each_user(chat, login_as):
    chat.say("my secret craving", "Noted.")
    other = Chat(chat.url, login_as(), chat.model)
    assert other.history() == []
    other.say("hello", "Hi.")
    assert "secret" not in json.dumps(chat.model.requests[-1])
    assert [m["content"].strip() for m in chat.history()] == ["my secret craving", "Noted."]


def test_chat_checks_the_token_and_the_message(client, auth):
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 401
    assert client.get("/api/chat/history").status_code == 401
    for bad in ("", "   ", "x" * 1001, "nul \x00"):
        response = client.post("/api/chat", json={"message": bad}, headers=auth)
        assert response.status_code == 422, bad


def test_order_events_stream_each_status(server_url, login_as, monkeypatch):
    headers = login_as()
    with httpx.Client(base_url=server_url, headers=headers, timeout=60) as http:
        http.post("/api/cart/items", json={"dish_id": "D1"}).raise_for_status()
        preview = http.post("/api/orders/preview").json()
        body = {"confirmation_id": preview["confirmation_id"]}
        order_id = http.post("/api/orders", json=body).json()["id"]
        other = httpx.get(
            f"{server_url}/api/orders/{order_id}/events", headers=login_as(), timeout=60
        )
        assert other.status_code == 404

        statuses = iter(["PLACED", "PLACED", "ACCEPTED", "DELIVERED"])
        monkeypatch.setattr("app.services.orders.order_status", lambda order: next(statuses))
        monkeypatch.setattr(order_routes, "POLL_SECONDS", 0.1)
        events = parse_events(http.get(f"/api/orders/{order_id}/events").text)
    assert [data["status"] for _, data in events] == ["PLACED", "ACCEPTED", "DELIVERED"]
    assert events[0] == ("status", {"order_id": order_id, "status": "PLACED"})
