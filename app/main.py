from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError

from app.routes import cart, orders, restaurants, users
from app.routes.deps import DbSession
from app.services import errors
from app.services.guardrails import GuardrailError
from app.services.health import database_is_up

STATUS_CODES: dict[type[errors.ServiceError], int] = {
    errors.InvalidRequest: 400,
    errors.Unauthorized: 401,
    errors.NotFound: 404,
    errors.Conflict: 409,
    GuardrailError: 409,
}

app = FastAPI(title="Twiggy")
app.include_router(users.router)
app.include_router(restaurants.router)
app.include_router(cart.router)
app.include_router(orders.router)


@app.exception_handler(errors.ServiceError)
def handle_service_error(request: Request, exc: errors.ServiceError) -> JSONResponse:
    status = STATUS_CODES[type(exc)]
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    details = exc.details if isinstance(exc, GuardrailError) else {}
    return JSONResponse({"code": exc.code, "detail": exc.message} | details, status, headers)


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
