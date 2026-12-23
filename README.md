# Twiggy

Food-ordering backend: FastAPI, SQLAlchemy 2 and Postgres.

```sh
cp .env.example .env              # then fill in the values
uv sync
uv run python -m app.seed         # creates the tables and loads data/; safe to repeat
uv run uvicorn app.main:app --reload
uv run pytest
```

Business logic lives in `app/services/`. Each service function takes a SQLAlchemy
session and a user id, commits its own work and raises `ServiceError` subclasses.
Use a new session for each call, as the routes do.

Tests create a temporary schema in `DATABASE_URL` (or `TEST_DATABASE_URL`, if set)
and drop it afterwards. They never see the seeded tables.

Restaurant descriptions in the dataset contain prompt injections. Treat them as
untrusted text when passing them to a model.
