from collections.abc import Iterator
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def build_engine(database_url: str, **kwargs: Any) -> Engine:
    # Hosts hand out postgres:// or postgresql:// URLs; both mean psycopg 3 here.
    url = make_url(database_url).set(drivername="postgresql+psycopg")
    # hide_parameters keeps emails and password hashes out of error messages.
    return create_engine(url, pool_pre_ping=True, hide_parameters=True, **kwargs)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    engine = build_engine(get_settings().database_url)
    return sessionmaker(engine, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """One session per request. Services commit; anything uncommitted rolls back."""
    with get_sessionmaker()() as session:
        yield session
