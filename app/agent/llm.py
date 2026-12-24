"""Streaming calls to Groq, with retries."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import groq

from app.config import get_settings

TRIES = 3
# Groq can ask for a wait of many minutes once a daily limit is reached.
LONGEST_WAIT = 60.0


class BadToolCall(Exception):
    """The model made a tool call that cannot be run. The message says why."""


class StreamStopped(Exception):
    """Groq ended a reply early."""


@dataclass
class ToolCall:
    id: str
    name: str = ""
    arguments: str = ""


@dataclass
class Reply:
    content: str = ""
    tool_call: ToolCall | None = None
    tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    waited: float = 0.0  # Seconds spent waiting for Groq's rate limit.


@lru_cache
def get_groq() -> groq.AsyncGroq:
    settings = get_settings()
    if not settings.groq_api_key or not settings.llm_model:
        raise RuntimeError("GROQ_API_KEY and LLM_MODEL must be set to use the chat")
    # complete() does the retrying.
    return groq.AsyncGroq(api_key=settings.groq_api_key, max_retries=0, timeout=60)


async def complete(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    tool_choice: str,
    on_token: Callable[[str], None],
) -> Reply:
    """Get one model reply, passing its text to on_token as it arrives."""
    waited = 0.0
    for attempt in range(1, TRIES + 1):
        reply = Reply(waited=waited)
        try:
            await _stream(reply, messages, tools, tool_choice, on_token)
            return reply
        except groq.APIError as error:
            if _is_bad_output(error):
                raise BadToolCall(error.message) from error
            wait = _retry_wait(error, attempt)
            # Once text has been shown, starting again would repeat it.
            if attempt == TRIES or wait is None or wait > LONGEST_WAIT or reply.content:
                raise
            await asyncio.sleep(wait)
            if isinstance(error, groq.RateLimitError):
                waited += wait
    raise AssertionError("unreachable")


async def _stream(
    reply: Reply,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    tool_choice: str,
    on_token: Callable[[str], None],
) -> None:
    stream = await get_groq().chat.completions.create(
        model=get_settings().llm_model,
        messages=messages,
        tools=tools,
        tool_choice=tool_choice,
        temperature=0.2,
        reasoning_effort="low",
        include_reasoning=False,
        parallel_tool_calls=False,
        stream=True,
    )
    async for chunk in stream:
        usage = (chunk.x_groq and chunk.x_groq.usage) or chunk.usage
        if usage:
            reply.tokens = usage.total_tokens
            reply.input_tokens = usage.prompt_tokens
            reply.output_tokens = usage.completion_tokens
        if chunk.x_groq and chunk.x_groq.error:
            if "tool_use_failed" in chunk.x_groq.error:
                raise BadToolCall(chunk.x_groq.error)
            raise StreamStopped(chunk.x_groq.error)
        for choice in chunk.choices:
            if choice.delta.content:
                reply.content += choice.delta.content
                on_token(choice.delta.content)
            for part in choice.delta.tool_calls or []:
                if part.index != 0:
                    continue  # Parallel calls are off; if more arrive, only the first runs.
                if reply.tool_call is None:
                    reply.tool_call = ToolCall(id=part.id or "call_0")
                if part.function:
                    reply.tool_call.name += part.function.name or ""
                    reply.tool_call.arguments += part.function.arguments or ""


def _is_bad_output(error: groq.APIError) -> bool:
    """Whether Groq rejected what the model wrote, rather than our request.

    The code is tool_use_failed, or another one when the output could not be parsed at
    all. Every such error comes with the failed_generation.
    """
    body = error.body
    if isinstance(body, dict):
        body = body.get("error", body)
    if not isinstance(body, dict):
        return False
    return body.get("code") == "tool_use_failed" or "failed_generation" in body


def _retry_wait(error: groq.APIError, attempt: int) -> float | None:
    """Seconds to wait before trying again, or None if that would not help."""
    if isinstance(error, groq.RateLimitError):
        try:
            return max(0.0, float(error.response.headers["retry-after"]))
        except (KeyError, ValueError):
            return 2.0**attempt
    if isinstance(error, (groq.APIConnectionError, groq.InternalServerError)):
        return 2.0 ** (attempt - 1)
    return None
