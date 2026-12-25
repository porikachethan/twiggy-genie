from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError

from app.mcp_server import BearerAuth, mcp
from app.ratelimit import McpRateLimit, RateLimited, too_many_requests
from app.routes import cart, chat, orders, restaurants, users
from app.routes.deps import DbSession
from app.services import errors
from app.services.guardrails import GuardrailError
from app.services.health import database_is_up
from app.web import add_web

STATUS_CODES: dict[type[errors.ServiceError], int] = {
    errors.InvalidRequest: 400,
    errors.Unauthorized: 401,
    errors.NotFound: 404,
    errors.Conflict: 409,
    GuardrailError: 409,
}

# Importing app.mcp_server registered the tools. This also creates mcp.session_manager.
mcp_app = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy", lifespan=lifespan)
app.add_middleware(McpRateLimit)
app.add_middleware(BearerAuth)  # Added last, so it runs first.
app.include_router(users.router)
app.include_router(restaurants.router)
app.include_router(cart.router)
app.include_router(orders.router)
app.include_router(chat.router)
# Not app.mount: the MCP app already serves /mcp, so mounting would give /mcp/mcp.
app.router.routes.extend(mcp_app.routes)


@app.exception_handler(errors.ServiceError)
def handle_service_error(request: Request, exc: errors.ServiceError) -> JSONResponse:
    status = STATUS_CODES[type(exc)]
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    details = exc.details if isinstance(exc, GuardrailError) else {}
    return JSONResponse({"code": exc.code, "detail": exc.message} | details, status, headers)


@app.exception_handler(RateLimited)
def handle_rate_limited(request: Request, exc: RateLimited) -> JSONResponse:
    return too_many_requests(exc)


@app.exception_handler(RequestValidationError)
def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's default response echoes the input, which can include a password.
    problems = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
    return JSONResponse({"code": "invalid_input", "detail": problems}, 422)


@app.exception_handler(DataError)
def handle_data_error(request: Request, exc: DataError) -> JSONResponse:
    # Values Postgres cannot store or compare, such as NUL bytes in text.
    return JSONResponse({"code": "invalid_input", "detail": "Invalid value in request."}, 422)


@app.get("/health")
def health(session: DbSession) -> JSONResponse:
    if database_is_up(session):
        return JSONResponse({"status": "ok"})
    return JSONResponse({"status": "database unavailable"}, 503)


add_web(app)
