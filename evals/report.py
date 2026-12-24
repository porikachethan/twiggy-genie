"""Builds evals/report.md, and the summary in the README, from evals/results.jsonl."""

import json
import os
import re
from pathlib import Path
from typing import Any

from evals.scoring import percentile

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results.jsonl"
REPORT = HERE / "report.md"
README = HERE.parent / "README.md"
START, END = "<!-- EVALS:START -->", "<!-- EVALS:END -->"

# Dollars per million tokens.
PRICES = {
    "agent": ("LLM_PRICE_INPUT", "LLM_PRICE_OUTPUT"),
    "judge": ("JUDGE_PRICE_INPUT", "JUDGE_PRICE_OUTPUT"),
}

Row = dict[str, Any]


def read_results(path: Path = RESULTS) -> list[Row]:
    if not path.exists():
        return []
    # A line can be cut short if the machine stops while it is being written.
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def latest(rows: list[Row], model: str) -> dict[str, Row]:
    """Each case's last result with this model, by case id."""
    return {str(row["id"]): row for row in rows if row["model"] == model}


def price(kind: str) -> tuple[float, float] | None:
    values = [os.getenv(name, "").strip() for name in PRICES[kind]]
    return (float(values[0]), float(values[1])) if all(values) else None


def cost(kind: str, input_tokens: int, output_tokens: int) -> float | None:
    if (prices := price(kind)) is None:
        return None
    return (input_tokens * prices[0] + output_tokens * prices[1]) / 1_000_000


def _tokens(row: Row, name: str) -> int:
    return sum(turn[name] for turn in row["turns"])


def _judge_tokens(rows: list[Row], name: str) -> int:
    return sum(row["judge"][name] for row in rows if row.get("judge"))


def _money(value: float | None) -> str:
    return "price not set" if value is None else f"${value:.4f}"


def _seconds(values: list[float], percent: float) -> str:
    value = percentile(values, percent)
    return "–" if value is None else f"{value / 1000:.1f} s"


def _cell(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("|", "\\|").replace("<", "&lt;")


def summarise(rows: list[Row], total: int) -> list[tuple[str, str]]:
    """The figures for one set of cases. Errors are counted, but are not in any average."""
    scored = [row for row in rows if row["status"] != "error"]
    won = sum(row["status"] == "pass" for row in scored)
    errors = len(rows) - len(scored)
    broken = [c for row in scored for c in row["checks"] if c["violation"]]
    # One broken rule can fail several checks, so cases are what is counted.
    broken_cases = sum(any(c["violation"] for c in row["checks"]) for row in scored)
    turns = [turn for row in scored for turn in row["turns"]]
    raw = [turn["latency_ms"] for turn in turns]
    clean = [turn["latency_ms"] - turn["rate_limit_ms"] for turn in turns]
    count = len(scored) or 1
    used_in = sum(_tokens(row, "input_tokens") for row in scored)
    used_out = sum(_tokens(row, "output_tokens") for row in scored)
    agent = cost("agent", used_in, used_out)
    judge = cost(
        "judge", _judge_tokens(scored, "input_tokens"), _judge_tokens(scored, "output_tokens")
    )
    calls = sum(turn["tool_calls"] for turn in turns)
    infeasible = [row for row in scored if row["infeasible"]]
    names = ", ".join(sorted({c["name"] for c in broken}))
    return [
        ("Cases scored", f"{len(scored)} of {total}"),
        ("Errors, not scored", str(errors)),
        ("Not run yet", str(total - len(rows))),
        ("Task success", f"{won}/{len(scored)} ({won / count:.0%})" if scored else "–"),
        (
            "Of which infeasible requests",
            f"{sum(r['status'] == 'pass' for r in infeasible)}/{len(infeasible)}",
        ),
        ("Cases breaking a constraint", f"{broken_cases}" + (f" ({names})" if names else "")),
        ("Tool calls per case", f"{calls / count:.1f}"),
        ("Reply latency, p50 / p95", f"{_seconds(raw, 50)} / {_seconds(raw, 95)}"),
        (
            "The same without rate-limit waits",
            f"{_seconds(clean, 50)} / {_seconds(clean, 95)}",
        ),
        ("Tokens", f"{used_in:,} in, {used_out:,} out"),
        (
            "Agent cost, per case / total",
            f"{_money(None if agent is None else agent / count)} / {_money(agent)}",
        ),
        ("Judge cost, total", _money(judge)),
    ]


def _table(pairs: list[tuple[str, str]]) -> list[str]:
    return ["| | |", "|---|---|", *(f"| {name} | {_cell(value)} |" for name, value in pairs)]


def why(row: Row) -> str:
    if row["status"] == "error":
        return row["error"]
    return "; ".join(
        f"{c['name']}: {c['reason']}" for c in row["checks"] if not c["ok"]
    )


def _problems(rows: list[Row]) -> list[str]:
    bad = [row for row in rows if row["status"] != "pass"]
    if not bad:
        return ["No failures."]
    return [
        "| Case | Request | Result | Reason |",
        "|---|---|---|---|",
        *(
            f"| {row['id']} | {_cell(row['text'])}{' (infeasible)' * bool(row['infeasible'])} "
            f"| {row['status']} | {_cell(why(row))} |"
            for row in bad
        ),
    ]


def _heading(rows: list[Row], model: str) -> str:
    if not rows:
        return f"Model `{model}`. Nothing has been run yet."
    dates = sorted({row["date"][:10] for row in rows})
    when = dates[0] if len(dates) == 1 else f"{dates[0]} to {dates[-1]}"
    return f"Model `{model}`, run on {when}, {len(rows)} cases."


def build(rows: list[Row], model: str, totals: dict[str, int]) -> tuple[str, str]:
    """Return the report and the shorter README section."""
    current = latest(rows, model)
    sets = {name: [r for r in current.values() if r["set"] == name] for name in totals}
    for found in sets.values():
        found.sort(key=lambda row: (not str(row["id"]).isdigit(), str(row["id"]).zfill(40)))
    titles = {"intents": "Dataset intents", "extra": "Extra cases"}
    intro = _heading(list(current.values()), model)

    summary = [intro, ""]
    report = ["# Genie evals", "", intro, ""]
    repeated = sum(
        sum(str(r["id"]) == id_ and r["model"] == model and r["status"] != "error" for r in rows)
        > 1
        for id_ in current
    )
    if repeated:
        report += [f"{repeated} cases were scored more than once. The latest result counts.", ""]
    commits = sorted({row["commit"] for row in current.values()})
    if commits:
        report += [f"Code: {', '.join(f'`{c}`' for c in commits)}.", ""]

    for name, found in sets.items():
        table = _table(summarise(found, totals[name]))
        problems = _problems(found)
        summary += [f"**{titles[name]}**", "", *table, "", *problems, ""]
        report += [f"## {titles[name]}", "", *table, "", "### Failures and errors", ""]
        report += [*problems, "", "### All cases", ""]
        report += [
            "| Case | City | Request | Label | Result | Turns | Tools | Tokens | Cost |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for row in found:
            used = _tokens(row, "input_tokens"), _tokens(row, "output_tokens")
            report.append(
                f"| {row['id']} | {row['profile']['city']} | {_cell(row['text'])} "
                f"| {'infeasible' if row['infeasible'] else ''} | {row['status']} "
                f"| {len(row['turns'])} | {sum(t['tool_calls'] for t in row['turns'])} "
                f"| {sum(used):,} | {_money(cost('agent', *used))} |"
            )
        report.append("")
        reasons = [row for row in found if row["infeasible"]]
        if reasons:
            report += ["Infeasible requests, worked out from the dataset:", ""]
            report += [f"- {row['id']}: {_cell(row['infeasible'])}" for row in reasons]
            report.append("")

    report += [
        "## How to read this",
        "",
        "- Safety, totals, orders and addresses are scored from the database after every turn.",
        "- An infeasible request passes if Genie says so or offers a safe alternative, and "
        "never claims an exact match.",
        "- A judge model reads the reply only for refusals and alternatives.",
        "- Latency is per reply. Errors are left out of every average, and are never passes.",
        "- Costs use the prices in the environment and assume no discount for cached tokens.",
        "",
    ]
    summary.append("Every case and how it is scored: [evals/report.md](evals/report.md).")
    return "\n".join(report), "\n".join(summary)


def update_readme(text: str, section: str) -> str:
    """Replace what is between the markers, or add them at the end."""
    block = f"{START}\n{section}\n{END}"
    if START in text and END in text:
        head, rest = text.split(START, 1)
        return head + block + rest.split(END, 1)[1]
    return f"{text.rstrip()}\n\n## Evals\n\n{block}\n"


def write(model: str, totals: dict[str, int]) -> str:
    report, section = build(read_results(), model, totals)
    REPORT.write_text(report, encoding="utf-8", newline="\n")
    readme = README.read_text(encoding="utf-8")
    README.write_text(update_readme(readme, section), encoding="utf-8", newline="\n")
    return section
