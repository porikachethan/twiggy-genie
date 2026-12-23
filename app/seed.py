"""Create the tables and load the dataset: python -m app.seed

Rows are upserted by dataset id, so it is safe to run repeatedly.
"""

import json
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import ROOT
from app.db import get_sessionmaker
from app.models import Base, Dish, Restaurant
from app.services.guardrails import normalise_allergens

DATA_DIR = ROOT / "data"
BATCH_SIZE = 1000


def _upsert(session: Session, model: type[Base], rows: list[dict[str, Any]]) -> None:
    columns = [c.name for c in model.__table__.columns]
    for start in range(0, len(rows), BATCH_SIZE):
        batch = [{c: row[c] for c in columns} for row in rows[start : start + BATCH_SIZE]]
        stmt = insert(model).values(batch)
        updates = {c: stmt.excluded[c] for c in columns if c != "id"}
        session.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=updates))


def seed(session: Session, data_dir: Path = DATA_DIR) -> tuple[int, int]:
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    # A misspelt allergen would never be blocked, so fail here instead.
    dishes = [d | {"allergens": normalise_allergens(d["allergens"])} for d in dishes]
    Base.metadata.create_all(session.connection())
    _upsert(session, Restaurant, restaurants)
    _upsert(session, Dish, dishes)
    session.commit()
    return len(restaurants), len(dishes)


if __name__ == "__main__":
    with get_sessionmaker()() as db:
        n_restaurants, n_dishes = seed(db)
    print(f"Seeded {n_restaurants} restaurants and {n_dishes} dishes.")
