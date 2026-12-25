"""Tests run in a throwaway Postgres schema that is dropped afterwards.

Connections see only that schema (search_path leaves out public), so a test
cannot read or change seeded data even by mistake.
"""

import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app import db, mcp_server, ratelimit
from app.agent import tools
from app.config import get_settings
from app.db import build_engine, get_session
from app.main import app
from app.models import Base, Dish, Restaurant
from app.services.geo import CITY_CENTRES

LAT, LNG = CITY_CENTRES["Bengaluru"]


def restaurant(id: str, **overrides) -> Restaurant:
    values = dict(
        id=id, name=f"Restaurant {id}", city="Bengaluru", cuisine="South Indian",
        description="Test", lat=LAT, lng=LNG, rating=4.0, open_hours="10:00-23:00",
        is_open=True, price_band=2,
    )  # fmt: skip
    return Restaurant(**values | overrides)


def dish(id: str, restaurant_id: str, **overrides) -> Dish:
    values = dict(
        id=id, restaurant_id=restaurant_id, name=f"Dish {id}", veg_type="veg",
        jain_friendly=False, spice_level=1, allergens=[], price=100, prep_minutes=10, rating=4.0,
    )  # fmt: skip
    return Dish(**values | overrides)


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    url = get_settings().database_url
    url = os.getenv("TEST_DATABASE_URL") or url
    schema = f"twiggy_test_{uuid.uuid4().hex}"
    admin = build_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    test_engine = build_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with test_engine.connect() as conn:
            assert conn.scalar(text("SHOW search_path")) == schema
        Base.metadata.create_all(test_engine)
        with Session(test_engine) as session:
            session.add_all(
                [
                    restaurant("R1", rating=4.5),
                    # 0.1 degrees of latitude is 11.12 km, or 33.4 minutes at 20 km/h.
                    restaurant("R2", cuisine="Chinese", lat=LAT + 0.1, rating=3.5),
                    restaurant("R3", is_open=False),
                    restaurant("R4", city="Pune"),
                ]
            )
            session.flush()
            session.add_all(
                [
                    dish("D1", "R1", name="Masala Dosa", spice_level=4, price=300),
                    dish("D2", "R1", name="Plain Dosa", spice_level=0, price=80, prep_minutes=20),
                    dish("D3", "R1", name="Chicken 65", veg_type="nonveg", spice_level=5),
                    dish("D4", "R2", name="100% Veg Noodles", allergens=["gluten", "soy"]),
                    dish("D5", "R3", name="Closed Idli"),
                    dish("D6", "R4", name="Pune Dosa"),
                    dish("D7", "R2", name="Egg Fried Rice", veg_type="egg"),
                ]
            )
            session.commit()
        yield test_engine
    finally:
        test_engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture(autouse=True)
def fresh_limits() -> None:
    """All tests share one address, so without this they would limit each other."""
    for limiter in (ratelimit.CHAT, ratelimit.LOGIN, ratelimit.EVAL_TOKEN, ratelimit.MCP):
        limiter.reset()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as db:
        yield db


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    factory = sessionmaker(engine, expire_on_commit=False)

    def override() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_session] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def login_as(client: TestClient) -> Callable[..., dict[str, str]]:
    """Create a fresh user and return their Authorization header."""

    def make(city: str = "Bengaluru", **profile) -> dict[str, str]:
        body = {"diet": "nonveg", "city": city} | profile
        response = client.post("/api/eval/token", json=body)
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    return make


@pytest.fixture
def auth(login_as) -> dict[str, str]:
    return login_as()


@pytest.fixture
def user_id(auth) -> int:
    import jwt

    token = auth["Authorization"].removeprefix("Bearer ")
    return int(jwt.decode(token, options={"verify_signature": False})["sub"])


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def server_url(engine: Engine) -> Iterator[str]:
    """Run the app, lifespan included. Shared because the lifespan can run only once."""
    factory = sessionmaker(engine, expire_on_commit=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mcp_server, "get_sessionmaker", lambda: factory)
        patch.setattr(db, "get_sessionmaker", lambda: factory)
        thread.start()
        deadline = time.monotonic() + 15
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        settings = replace(get_settings(), mcp_url=f"{url}/mcp")
        patch.setattr(tools, "get_settings", lambda: settings)
        yield url
        server.should_exit = True
        thread.join(timeout=15)


@pytest.fixture
def mcp_url(server_url: str) -> str:
    return f"{server_url}/mcp"
