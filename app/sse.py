"""Server-sent events."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from fastapi.responses import StreamingResponse

PING_SECONDS = 15

_running: set[asyncio.Task[None]] = set()


def format_event(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def sse_response(events: AsyncIterator[str]) -> StreamingResponse:
    # X-Accel-Buffering stops nginx-style proxies from holding events back.
    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(_with_pings(events), media_type="text/event-stream", headers=headers)


async def _with_pings(events: AsyncIterator[str]) -> AsyncIterator[str]:
    """Send a comment after every PING_SECONDS of silence, so proxies keep the stream open."""
    upcoming = asyncio.ensure_future(anext(events, None))
    try:
        while True:
            # Unlike wait_for, wait leaves the pending event running on a timeout.
            done, _ = await asyncio.wait({upcoming}, timeout=PING_SECONDS)
            if not done:
                yield ": ping\n\n"
                continue
            event = upcoming.result()
            if event is None:
                return
            yield event
            upcoming = asyncio.ensure_future(anext(events, None))
    finally:
        upcoming.cancel()


async def stream_work(
    work: Callable[[Callable[[str, dict[str, Any]], None]], Awaitable[None]],
) -> AsyncIterator[str]:
    """Run work(emit) in its own task and yield what it emits.

    The task finishes even if the client disconnects, so an order that is being
    placed is not cut off and the chat history stays complete.
    """
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def run() -> None:
        try:
            await work(lambda name, data: queue.put_nowait(format_event(name, data)))
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(run())
    _running.add(task)  # The event loop itself keeps only a weak reference.
    task.add_done_callback(_running.discard)
    while (event := await queue.get()) is not None:
        yield event
