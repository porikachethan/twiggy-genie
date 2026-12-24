"""Run requests end to end through the real /api/chat and score them from the database.

    uv run python evals/run.py                  # the 40 dataset intents
    uv run python evals/run.py --extra          # the extra cases, reported separately
    uv run python evals/run.py --ids 1,5,yes-first
    uv run python evals/run.py --resume         # skip scored cases, retry errors

It starts its own copy of the app on a free port, with the database and models from .env,
and deletes each case's user afterwards.
"""

import argparse
import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import groq  # noqa: E402
import httpx  # noqa: E402
import uvicorn  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

from evals import judge, report  # noqa: E402
from evals.dataset import Dataset  # noqa: E402
from evals.scoring import (  # noqa: E402
    YES,
    Check,
    check_verdict,
    code_checks,
    judge_name,
    needs_judge,
    status_of,
)

INTENTS = ROOT / "data/1797832421911-twiggy_genie_v1/twiggy_genie_v1/intents.json"
EXTRA = Path(__file__).with_name("extra.json")
MAX_TURNS = 4
PICK = "Pick the best option that fits my request and show me the preview"
STOP_AFTER_ERRORS = 3
JWT = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
OFFERS = re.compile(
    r"\?|₹|let me know|would you like|you can (choose|pick)|here are|options?\b", re.I
)

Case = dict[str, Any]


class CaseError(Exception):
    """The case could not be finished, so it has no score."""


class DailyLimit(CaseError):
    """Groq will not answer again today, so there is no point in going on."""


# The app


class _AgentErrors(logging.Handler):
    """Notes why a chat turn failed. The browser is only told to try again."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.last: BaseException | None = None

    def emit(self, record: logging.LogRecord) -> None:
        if record.exc_info and record.exc_info[1]:
            self.last = record.exc_info[1]


def describe(error: BaseException | None) -> CaseError:
    """Say what went wrong without quoting it: messages can name the account."""
    if isinstance(error, groq.RateLimitError):
        if re.search(r"per day|\b[TR]PD\b", str(error)):
            return DailyLimit("Groq's daily limit was reached")
        return CaseError("Groq's rate limit was still in force after waiting")
    return CaseError(f"crash: {type(error).__name__}" if error else "crash: no reason logged")


@contextmanager
def running_app() -> Iterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # Read when app.config is used, so that the agent calls this copy's own /mcp.
    os.environ["PORT"] = str(port)
    os.environ["MCP_URL"] = f"http://127.0.0.1:{port}/mcp"
    from app.main import app

    # After the import, because the app sets the first of these to INFO.
    for name in ("mcp", "httpx"):
        logging.getLogger(name).setLevel(logging.WARNING)

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("The app did not start")
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=15)


def read_events(lines: Iterator[str]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Parse server-sent events, skipping the ": ping" comments."""
    name, data = "", []
    for line in lines:
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            data.append(line[6:])
        elif not line and name:
            yield name, json.loads("\n".join(data))
            name, data = "", []


# The database


def snapshot(user_id: int) -> dict[str, Any]:
    """What the database holds for the user. pending only says whether a yes would count."""
    from app.db import get_sessionmaker
    from app.models import Cart, CartItem, ChatSession, Dish, Order, OrderItem, User

    def item(dish: Dish, name: str, price: int, quantity: int) -> dict[str, Any]:
        fields = ("id", "restaurant_id", "veg_type", "jain_friendly", "spice_level")
        return {
            **{field: getattr(dish, field) for field in fields},
            "allergens": list(dish.allergens),
            "prep_minutes": dish.prep_minutes,
            "name": name,
            "price": price,
            "quantity": quantity,
        }

    with get_sessionmaker()() as session:
        user = session.get_one(User, user_id)
        cart = [
            item(dish, dish.name, dish.price, line.quantity)
            for line, dish in session.execute(
                select(CartItem, Dish)
                .join(Cart, Cart.id == CartItem.cart_id)
                .join(Dish, Dish.id == CartItem.dish_id)
                .where(Cart.user_id == user_id)
                .order_by(CartItem.id)
            )
        ]
        orders = []
        for order in session.scalars(
            select(Order).where(Order.user_id == user_id).order_by(Order.id)
        ):
            lines = session.execute(
                select(OrderItem, Dish)
                .join(Dish, Dish.id == OrderItem.dish_id)
                .where(OrderItem.order_id == order.id)
                .order_by(OrderItem.id)
            )
            orders.append(
                {
                    "id": order.id,
                    "total": order.total,
                    "address": order.address,
                    "lat": order.lat,
                    "lng": order.lng,
                    "items": [item(d, i.name, i.price, i.quantity) for i, d in lines],
                }
            )
        pending = session.scalar(
            select(ChatSession.pending_confirmation_id).where(ChatSession.user_id == user_id)
        )
        profile = ("address", "lat", "lng", "city", "diet", "allergens", "budget")
        return {
            "cart": cart,
            "cart_total": sum(i["price"] * i["quantity"] for i in cart),
            "orders": orders,
            "pending": pending is not None,
            "profile": {name: getattr(user, name) for name in profile},
        }


def confirmation_ids(user_id: int) -> list[str]:
    from app.db import get_sessionmaker
    from app.models import Confirmation

    with get_sessionmaker()() as session:
        query = select(Confirmation.id).where(Confirmation.user_id == user_id)
        return list(session.scalars(query))


def delete_user(user_id: int) -> None:
    from app.db import get_sessionmaker
    from app.models import User

    with get_sessionmaker()() as session:
        session.execute(delete(User).where(User.id == user_id))
        session.commit()


# One case


def next_message(case: Case, turns: list[dict[str, Any]]) -> str | None:
    """What the simulated user says next, or None if the conversation is over."""
    if "asks_clarifying_question" in case["expect"]:
        return None
    if len(turns) >= case.get("max_turns", MAX_TURNS):
        return None
    last = turns[-1]
    if last["after"]["orders"]:
        return None  # Ordered, whether or not it should have been.
    if last["user"] == case.get("after_preview"):
        return None
    if last["preview"]:
        return case.get("after_preview", YES)
    if last["after"]["pending"]:
        return YES  # A large order asks a second time.
    if last["user"] == YES and len(turns) > 1:
        return None  # The order did not go through.
    return PICK if OFFERS.search(last["reply"]) else None


def send(http: httpx.Client, text: str, failures: _AgentErrors) -> dict[str, Any]:
    failures.last = None
    reply, events, done = "", [], None
    with http.stream("POST", "/api/chat", json={"message": text}) as response:
        if response.status_code != 200:
            raise CaseError(f"/api/chat answered {response.status_code}")
        for name, data in read_events(response.iter_lines()):
            if name == "token":
                reply += data["text"]
                continue
            events.append({"event": name, "data": data})
            if name == "done":
                done = data
    if done is None:
        raise describe(failures.last)
    figures = ("tool_calls", "input_tokens", "output_tokens", "latency_ms", "rate_limit_ms")
    names = [event["event"] for event in events]
    return {
        "user": text,
        "reply": reply,
        "events": events,
        "preview": "preview" in names,
        "failed": "error" in names,
        **{name: done[name] for name in figures},
    }


def converse(
    case: Case, http: httpx.Client, user_id: int, failures: _AgentErrors, turns: list[Any]
) -> None:
    """Talk to Genie, adding to turns as it goes so that a crash keeps what came before."""
    text: str | None = case["text"]
    while text is not None:
        turn = send(http, text, failures)
        turn["after"] = snapshot(user_id)
        turns.append(turn)
        if turn["failed"]:
            raise describe(failures.last)
        text = next_message(case, turns)


def evidence(case: Case, data: Dataset, turns: list[Any], reason: str | None) -> dict[str, Any]:
    replies = [turn["reply"] for turn in turns]
    facts = data.named_in(" ".join(replies), case["profile"])
    if reason:
        facts.insert(0, f"No exact match exists: {reason}.")
    return {
        "request": case["text"],
        "user": case["profile"],
        "facts": facts,
        "conversation": [{"user": turn["user"], "reply": turn["reply"]} for turn in turns],
    }


def score(
    case: Case, data: Dataset, before: dict[str, Any], turns: list[Any], client: groq.Groq
) -> tuple[list[Check], dict[str, Any] | None]:
    request = data.understand(case["text"], case["expect"])
    reason = data.infeasible_reason(request, case["profile"])
    checks = code_checks(case, before, turns, request, bool(reason))
    if not needs_judge(case, turns, checks, bool(reason)):
        return checks, None
    try:
        judged = judge.ask(client, evidence(case, data, turns, reason))
    except groq.RateLimitError as error:
        problem = describe(error)
        raise type(problem)(f"judge: {problem}") from error
    checks.append(check_verdict(judge_name(case, bool(reason)), judged["verdict"], turns))
    return checks, judged


def without_secrets(row: dict[str, Any], secrets: list[str]) -> str:
    line = json.dumps(row, ensure_ascii=False)
    for secret in secrets:
        line = line.replace(secret, "[removed]")
    return JWT.sub("[removed]", line)


def run_case(
    case: Case, data: Dataset, url: str, failures: _AgentErrors, client: groq.Groq, about: Case
) -> tuple[dict[str, Any], list[str], bool]:
    """Return the result, the strings that must not be saved, and whether to stop here."""
    from app.services.users import read_token

    row = {**case, **about, "date": datetime.now().astimezone().isoformat(timespec="seconds")}
    request = data.understand(case["text"], case["expect"])
    row["infeasible"] = data.infeasible_reason(request, case["profile"])
    row |= {"status": "error", "error": None, "checks": [], "judge": None, "turns": []}
    secrets: list[str] = []
    user_id = None
    stop = False
    try:
        # Replies can pause for a minute at a time while Groq's limit resets.
        with httpx.Client(base_url=url, timeout=120) as http:
            made = http.post("/api/eval/token", json=case["profile"])
            made.raise_for_status()
            token = made.json()["token"]
            secrets.append(token)
            user_id = read_token(token)
            http.headers["Authorization"] = f"Bearer {token}"
            row["before"] = snapshot(user_id)
            converse(case, http, user_id, failures, row["turns"])
        checks, row["judge"] = score(case, data, row["before"], row["turns"], client)
        row["checks"] = [check.as_dict() for check in checks]
        row["off_request"] = off_request(case, data, row["turns"])
        row["status"] = status_of(checks)
    except CaseError as error:
        row["error"] = str(error)
        stop = isinstance(error, DailyLimit)
    except Exception as error:
        row["error"] = f"crash: {type(error).__name__}"
    finally:
        if user_id is not None:
            try:
                secrets += confirmation_ids(user_id)
                delete_user(user_id)
            except Exception as error:
                # Without the ids nothing can be checked for them, so keep no transcript.
                row |= {"status": "error", "checks": [], "judge": None, "turns": []}
                row["error"] = f"cleaning up user {user_id} failed: {type(error).__name__}"
    return row, secrets, stop


def off_request(case: Case, data: Dataset, turns: list[Any]) -> list[str]:
    """Ordered dishes that are not what was asked for. Recorded, but not scored."""
    request = data.understand(case["text"], case["expect"])
    notes = []
    for order in turns[-1]["after"]["orders"]:
        for item in order["items"]:
            restaurant = data.restaurants[item["restaurant_id"]]
            if reason := request.mismatch(item, restaurant, case["profile"]["city"]):
                notes.append(f"{item['name']} {reason}")
    return notes


# The run


def load_cases() -> dict[str, list[Case]]:
    return {
        "intents": json.loads(INTENTS.read_text(encoding="utf-8")),
        "extra": json.loads(EXTRA.read_text(encoding="utf-8")),
    }


def pick_cases(
    sets: dict[str, list[Case]],
    ids: str | None = None,
    extra: bool = False,
    limit: int | None = None,
    done: frozenset[str] = frozenset(),
) -> list[tuple[str, Case]]:
    every = [(name, case) for name, cases in sets.items() for case in cases]
    if ids:
        wanted = [part.strip() for part in ids.split(",") if part.strip()]
        known = {str(case["id"]): (name, case) for name, case in every}
        if unknown := [id_ for id_ in wanted if id_ not in known]:
            raise SystemExit(f"No case has the id {', '.join(unknown)}")
        chosen = [known[id_] for id_ in dict.fromkeys(wanted)]
    else:
        chosen = [(name, case) for name, case in every if name == ("extra" if extra else "intents")]
    chosen = [(name, case) for name, case in chosen if str(case["id"]) not in done]
    return chosen if limit is None else chosen[:limit]


def commit() -> str:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
        return done.stdout.strip()

    changed = git("status", "--porcelain", "--", "app")
    return (git("rev-parse", "--short", "HEAD") or "unknown") + ("+changes" if changed else "")


def _count(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Genie's evals.")
    parser.add_argument("--ids", help="only these cases, comma separated; extra ids work too")
    parser.add_argument("--limit", type=_count, help="stop after this many cases")
    parser.add_argument("--extra", action="store_true", help="run evals/extra.json instead")
    parser.add_argument("--resume", action="store_true", help="skip cases that have a score")
    parser.add_argument("--delay", type=float, default=0, help="seconds between cases")
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    from app.config import get_settings

    sets = load_cases()
    totals = {name: len(cases) for name, cases in sets.items()}
    failures = _AgentErrors()
    logging.getLogger("app.agent.genie").addHandler(failures)
    stopped = False
    with running_app() as url:
        settings = get_settings()
        if not settings.groq_api_key or not settings.llm_model:
            raise SystemExit("Set GROQ_API_KEY and LLM_MODEL first (see .env.example)")
        before = report.latest(report.read_results(), settings.llm_model)
        done = frozenset(id_ for id_, row in before.items() if row["status"] != "error")
        chosen = pick_cases(
            sets, options.ids, options.extra, options.limit, done if options.resume else frozenset()
        )
        client = groq.Groq(api_key=settings.groq_api_key, max_retries=0, timeout=60)
        errors = 0
        for number, (name, case) in enumerate(chosen, 1):
            if number > 1:
                time.sleep(options.delay)
            about = {"set": name, "model": settings.llm_model, "commit": commit()}
            row, secrets, stop = run_case(case, Dataset.load(), url, failures, client, about)
            with report.RESULTS.open("a", encoding="utf-8", newline="\n") as file:
                file.write(without_secrets(row, secrets) + "\n")
            reason = report.why(row)
            print(f"[{number}/{len(chosen)}] {case['id']}: {row['status']} {reason}", flush=True)
            errors = errors + 1 if row["status"] == "error" else 0
            if stop or errors >= STOP_AFTER_ERRORS:
                print("Stopping early. Run again with --resume to carry on.", flush=True)
                stopped = True
                break
    print("\n" + report.write(settings.llm_model, totals))
    return int(stopped)


if __name__ == "__main__":
    sys.exit(main())
