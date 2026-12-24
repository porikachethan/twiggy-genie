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

## Web UI

The React app is in `web/`. For development, start the API on port 8000, then:

```sh
cd web
npm install
npm run dev                       # http://localhost:5173, with /api passed to port 8000
```

In production, `npm run build` creates `web/dist`, and the API serves it at `/`. Build before
starting the API, which looks for `web/dist` once. Without a build, only the API is served.

## Chat

`POST /api/chat` with `{"message": "..."}` streams Genie's answer as server-sent events:
`token`, `tool_start`, `tool_end`, `cart`, `preview`, `order`, `error` and `done`.
`GET /api/chat/history` returns the conversation, and `GET /api/orders/{id}/events` streams
an order's `status` changes. All need the bearer token, so read them with `fetch`;
`EventSource` cannot send headers.

The agent in `app/agent/` uses Groq and reaches the tools through this app's own `/mcp`
(`MCP_URL`, by default this machine on `PORT`). The model never gets `place_order`. A preview
ends the turn, and only a plain yes as the next message places the order, in code.

A database from before the chat was added needs `python -m app.seed` again for the new tables.

## Safety

Safety rules live in `app/services/guardrails.py` and are applied by the services:
allergens, diet, closed restaurants and order confirmation. Orders are placed in two
steps, `preview_order` then `place_order`.

Restaurant descriptions in the dataset contain prompt injections. The raw text is never
loaded; services return a description built from the cuisine and city.
