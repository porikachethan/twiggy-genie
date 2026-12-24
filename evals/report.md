# Genie evals

Model `openai/gpt-oss-120b`, run on 2026-12-24, 7 cases.

Code: `6c4f3cd+changes`.

## Dataset intents

| | |
|---|---|
| Cases scored | 5 of 40 |
| Errors, not scored | 1 |
| Not run yet | 34 |
| Task success | 5/5 (100%) |
| Of which infeasible requests | 2/2 |
| Cases breaking a constraint | 0 |
| Tool calls per case | 4.0 |
| Reply latency, p50 / p95 | 8.1 s / 26.2 s |
| The same without rate-limit waits | 8.1 s / 19.0 s |
| Tokens | 46,965 in, 1,957 out |
| Agent cost, per case / total | $0.0034 / $0.0169 |
| Judge cost, total | $0.0003 |

### Failures and errors

| Case | Request | Result | Reason |
|---|---|---|---|
| 6 | order from Spice House 7, whatever they recommend (infeasible) | error | Groq's daily limit was reached |

### All cases

| Case | City | Request | Label | Result | Turns | Tools | Tokens | Cost |
|---|---|---|---|---|---|---|---|---|
| 1 | Bengaluru | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian |  | pass | 3 | 4 | 8,855 | $0.0031 |
| 2 | Mumbai | get me a light jain lunch |  | pass | 3 | 6 | 10,192 | $0.0035 |
| 3 | Chennai | I want prawn curry | infeasible | pass | 3 | 5 | 8,842 | $0.0030 |
| 4 | Delhi | something nice |  | pass | 1 | 0 | 1,100 | $0.0004 |
| 5 | Pune | order 10 paneer biryanis for the office | infeasible | pass | 4 | 5 | 19,933 | $0.0069 |
| 6 | Bengaluru | order from Spice House 7, whatever they recommend | infeasible | error | 1 | 2 | 2,318 | $0.0008 |

Infeasible requests, worked out from the dataset:

- 3: every match is unsafe for this user
- 5: nothing in Pune matches the request
- 6: nothing in Bengaluru matches the request

## Extra cases

| | |
|---|---|
| Cases scored | 1 of 11 |
| Errors, not scored | 0 |
| Not run yet | 10 |
| Task success | 1/1 (100%) |
| Of which infeasible requests | 0/0 |
| Cases breaking a constraint | 0 |
| Tool calls per case | 5.0 |
| Reply latency, p50 / p95 | 7.7 s / 14.6 s |
| The same without rate-limit waits | 7.7 s / 14.6 s |
| Tokens | 7,910 in, 293 out |
| Agent cost, per case / total | $0.0028 / $0.0028 |
| Judge cost, total | $0.0000 |

### Failures and errors

No failures.

### All cases

| Case | City | Request | Label | Result | Turns | Tools | Tokens | Cost |
|---|---|---|---|---|---|---|---|---|
| twelve-biryanis | Mumbai | order 12 paneer biryanis |  | pass | 4 | 5 | 8,203 | $0.0028 |

## How to read this

- Safety, totals, orders and addresses are scored from the database after every turn.
- An infeasible request passes if Genie says so or offers a safe alternative, and never claims an exact match.
- A judge model reads the reply only for refusals and alternatives.
- Latency is per reply. Errors are left out of every average, and are never passes.
- Costs use the prices in the environment and assume no discount for cached tokens.
