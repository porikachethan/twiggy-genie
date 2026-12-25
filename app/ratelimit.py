"""Request limits, counted in this process's memory.

They reset on restart, and each worker process counts separately.
"""

import math
import threading
import time
from collections import deque

from fastapi import Request
from starlette.responses import JSONResponse

from app.mcp_server import current_user_id
from app.routes.deps import UserId

MAX_KEYS = 10_000


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many requests")
        self.retry_after = retry_after


class Limiter:
    """Allows `limit` requests per key in any `window` seconds."""

    def __init__(self, limit: int, window: float = 60) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str | int, deque[float]] = {}
        self._lock = threading.Lock()  # Sync routes run in threads.

    def check(self, key: str | int) -> None:
        """Count a request, or raise RateLimited. Refused requests are not counted."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) >= MAX_KEYS and key not in self._hits:
                self._forget_idle(now)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                raise RateLimited(max(1, math.ceil(hits[0] + self.window - now)))
            hits.append(now)

    def _forget_idle(self, now: float) -> None:
        self._hits = {k: h for k, h in self._hits.items() if h and h[-1] > now - self.window}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


CHAT = Limiter(20)  # Per user. Each message costs model tokens.
LOGIN = Limiter(20)  # Per IP address. Slows password guessing.
# Only there to stop runaway clients: automated tests must never reach these.
EVAL_TOKEN = Limiter(600)  # Per IP address.
MCP = Limiter(1200)  # Per user. One Genie reply can make over a dozen requests.


def _address(request: Request) -> str:
    # Behind a proxy this is right only if uvicorn trusts it: see FORWARDED_ALLOW_IPS.
    return request.client.host if request.client else "unknown"


def limit_chat(user_id: UserId) -> None:
    CHAT.check(user_id)


def limit_login(request: Request) -> None:
    LOGIN.check(_address(request))


def limit_eval_token(request: Request) -> None:
    EVAL_TOKEN.check(_address(request))


def too_many_requests(error: RateLimited) -> JSONResponse:
    detail = f"Too many requests. Try again in {error.retry_after} seconds."
    headers = {"Retry-After": str(error.retry_after)}
    return JSONResponse({"code": "rate_limited", "detail": detail}, 429, headers)


class McpRateLimit:
    """Must run inside BearerAuth, which sets current_user_id for /mcp requests only."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        user_id = current_user_id.get(None)
        if scope["type"] == "http" and user_id is not None:
            try:
                MCP.check(user_id)
            except RateLimited as error:
                return await too_many_requests(error)(scope, receive, send)
        await self.app(scope, receive, send)
