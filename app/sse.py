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
    return StreamingResponse(events, media_type="text/event-stream", headers=headers)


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
    while True:
        try:
            event = await asyncio.wait_for(queue.get(), PING_SECONDS)
        except TimeoutError:
            yield ": ping\n\n"
            continue
        if event is None:
            return
        yield event
