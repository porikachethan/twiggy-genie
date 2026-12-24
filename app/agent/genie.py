"""One chat turn: from the user's message to Genie's reply.

The confirmation gate lives here. The model can preview an order but cannot place
one. A preview saves its confirmation id with the chat session and ends the turn;
only a plain yes as the very next message makes this code place the order.
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any

from app.agent.confirm import is_yes
from app.agent.llm import BadToolCall, Reply, complete
from app.agent.prompt import system_prompt
from app.agent.tools import CART_TOOLS, PLACE_ORDER, Result, Toolbox, for_model, open_toolbox
from app.db import in_session
from app.services import chat

logger = logging.getLogger(__name__)
# At DEBUG the MCP library logs whole messages, which include confirmation ids.
logging.getLogger("mcp").setLevel(logging.INFO)

MAX_TOOL_CALLS = 10
SORRY = "Sorry, I'm having trouble right now. Please try again in a moment."
UNSURE_IF_PLACED = (
    "Sorry, something went wrong and I can't tell whether your order was placed. "
    "Please check your cart before trying again: it is empty if the order went through."
)
SUPERSEDED = (
    "You've sent another message, so I haven't kept this order ready. "
    "Ask me to preview it again."
)
EMPTY_CART = {"restaurant": None, "items": [], "total": 0}

Emit = Callable[[str, dict[str, Any]], None]


async def run_turn(turn: chat.Turn, token: str, emit: Emit, started: float) -> None:
    """Answer the user, reporting progress through emit. Never raises an Exception."""
    genie = _Genie(turn, emit)
    failure: Exception | None = None
    try:
        async with open_toolbox(turn.user_id, token) as toolbox:
            # Caught inside, because leaving the MCP client wraps errors in a group.
            try:
                await genie.answer(toolbox)
            except Exception as error:
                failure = error
    except Exception as error:
        failure = failure or error
    if failure is not None and not genie.finished:
        logger.error("Chat turn failed", exc_info=failure)
        genie.fail(SORRY)
    try:
        await in_session(chat.save_messages, turn.user_id, turn.number, genie.new_messages)
    except Exception:
        logger.exception("Could not save chat messages")
    emit(
        "done",
        {
            "tool_calls": genie.tool_calls,
            "tokens": genie.tokens,
            "input_tokens": genie.input_tokens,
            "output_tokens": genie.output_tokens,
            "rate_limit_ms": round(genie.waited * 1000),
            "latency_ms": round((time.monotonic() - started) * 1000),
        },
    )


class _Genie:
    def __init__(self, turn: chat.Turn, emit: Emit) -> None:
        self.turn = turn
        self.emit = emit
        self.new_messages: list[chat.Message] = []
        self.tool_calls = 0
        self.tokens = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.waited = 0.0
        self.finished = False

    async def answer(self, toolbox: Toolbox) -> None:
        pending = self.turn.pending_confirmation_id
        if pending and is_yes(self.turn.text):
            await self._place_order(toolbox, pending)
        else:
            await self._converse(toolbox)

    def say(self, text: str, *, display_only: bool = False) -> None:
        """End the turn with a message written by this code, not the model."""
        self.emit("token", {"text": text})
        self._finish(text)
        if display_only:
            self.new_messages[-1][chat.DISPLAY_ONLY] = True

    def fail(self, text: str) -> None:
        self.emit("error", {"message": text})
        self._finish(text)

    def _finish(self, text: str) -> None:
        self.new_messages.append({"role": "assistant", "content": text})
        self.finished = True

    # The model's loop

    async def _converse(self, toolbox: Toolbox) -> None:
        system = {
            "role": "system",
            "content": system_prompt(self.turn.profile, self.turn.cart),
        }
        correction: list[chat.Message] = []
        retried = False
        while True:
            messages = [system, *self.turn.messages, *self.new_messages, *correction]
            try:
                reply = await complete(
                    messages,
                    toolbox.offered,
                    "auto" if self.tool_calls < MAX_TOOL_CALLS else "none",
                    lambda text: self.emit("token", {"text": text}),
                )
                self.tokens += reply.tokens
                self.input_tokens += reply.input_tokens
                self.output_tokens += reply.output_tokens
                self.waited += reply.waited
                if reply.tool_call is None:
                    if reply.content.strip():
                        self._finish(reply.content)
                    else:
                        self.say("Sorry, I didn't catch that. Could you say it another way?")
                    return
                if self.tool_calls >= MAX_TOOL_CALLS:
                    raise RuntimeError("The model called a tool after reaching the limit")
                arguments = toolbox.parse(reply.tool_call)
            except BadToolCall as error:
                if retried:
                    raise
                retried = True
                note = f"Your last tool call failed: {error} Correct it and try again."
                correction = [{"role": "system", "content": note}]
                continue
            correction = []

            name = reply.tool_call.name
            result = await self._run_tool(toolbox, name, arguments)
            confirmation_id = None
            if name == "preview_order" and result.ok:
                data = dict(result.data)
                confirmation_id = data.pop("confirmation_id")
                result = Result(True, data)
            self._record(reply, arguments, for_model(name, result))
            if confirmation_id is not None:
                await self._show_preview(result.data, confirmation_id)
                return
            if name in CART_TOOLS and result.ok:
                self.emit("cart", result.data)

    async def _run_tool(
        self, toolbox: Toolbox, name: str, arguments: dict[str, Any], *, secret: bool = False
    ) -> Result:
        self.tool_calls += 1
        self.emit("tool_start", {"name": name})
        started = time.monotonic()
        ok = False
        try:
            result = await toolbox.run(name, arguments)
            ok = result.ok
            return result
        finally:
            shown = {} if secret else {k: _shorten(v) for k, v in arguments.items()}
            ms = round((time.monotonic() - started) * 1000)
            self.emit("tool_end", {"name": name, "args": shown, "ms": ms, "ok": ok})

    def _record(self, reply: Reply, arguments: dict[str, Any], result: dict[str, Any]) -> None:
        """Keep a tool call and its result, always together."""
        call = reply.tool_call
        function = {"name": call.name, "arguments": json.dumps(arguments, ensure_ascii=False)}
        self.new_messages += [
            {
                "role": "assistant",
                "content": reply.content,
                "tool_calls": [{"id": call.id, "type": "function", "function": function}],
            },
            {
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result, ensure_ascii=False),
            },
        ]

    # The confirmation gate

    async def _keep_pending(self, confirmation_id: str) -> bool:
        return await in_session(
            chat.set_pending, self.turn.user_id, self.turn.number, confirmation_id
        )

    async def _show_preview(self, preview: dict[str, Any], confirmation_id: str) -> None:
        if not await self._keep_pending(confirmation_id):
            self.say(SUPERSEDED)
            return
        self.emit("preview", preview)
        # Shown this text, the model copies it next time instead of calling preview_order.
        self.say(_describe_preview(preview), display_only=True)

    async def _place_order(self, toolbox: Toolbox, confirmation_id: str) -> None:
        arguments = {"confirmation_id": confirmation_id}
        try:
            result = await self._run_tool(toolbox, PLACE_ORDER, arguments, secret=True)
        except Exception:
            logger.exception("place_order did not answer")
            self.fail(UNSURE_IF_PLACED)
            return
        data = result.data
        if not result.ok:
            if data["code"] == "internal_error":
                self.fail(UNSURE_IF_PLACED)
            else:
                self.say(f"I couldn't place the order. {data['message']}")
        elif data["status"] == "needs_second_confirmation":
            if await self._keep_pending(data["confirmation_id"]):
                self.say(
                    f"This is a large order: the total is ₹{data['total']:,}. "
                    "Nothing has been ordered yet. Reply yes once more to order."
                )
            else:
                self.say(SUPERSEDED)
        else:
            self.emit(
                "order",
                {"order_id": data["order_id"], "status": "PLACED", "total": data["total"]},
            )
            self.emit("cart", EMPTY_CART)
            self.say(
                f"Your order is placed! Order #{data['order_id']}, total ₹{data['total']:,}."
            )


def _shorten(value: Any) -> Any:
    return value[:40] + "…" if isinstance(value, str) and len(value) > 40 else value


def _describe_preview(preview: dict[str, Any]) -> str:
    items = [
        f"- {item['quantity']} × {item['name']}: ₹{item['line_total']:,}"
        for item in preview["items"]
    ]
    return "\n".join(
        [
            f"Your order from {preview['restaurant']['name']}:",
            *items,
            f"Total: ₹{preview['total']:,}, arriving in about {preview['eta_minutes']} minutes",
            f"Deliver to: {preview['address'] or 'your saved location'}",
            "",
            "Reply yes to order.",
        ]
    )
