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

The MCP server is at `/mcp` (streamable HTTP) and takes the same bearer tokens as the API.
Its tools are in `app/mcp_server.py` and only call the services. When deploying, add the
public host name to `ALLOWED_HOSTS`, or `/mcp` rejects every request.

Safety rules live in `app/services/guardrails.py` and are applied by the services:
allergens, diet, closed restaurants and order confirmation. Orders are placed in two
steps, `preview_order` then `place_order`.

Restaurant descriptions in the dataset contain prompt injections. The raw text is never
loaded; services return a description built from the cuisine and city.
