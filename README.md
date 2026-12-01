# breakfix

**Break a running app on purpose. Let AI agents find and fix the bug. Grade them with tests
they never see.**

breakfix is a test range for AI agents that debug and fix software. It runs a small but
realistic business system, changes something *outside* the app the way the real world does
(an upstream API starts returning cents instead of dollars, a token expires sooner), and
confirms a customer-visible failure. A team of Claude agents then gets the support ticket.
They must find the root cause, patch the code and prove the fix with a regression test.
breakfix grades them with a fixed rubric and **hidden** acceptance tests, no AI judge.

Formerly `sap-agent-harness`. **Live demo** (recorded runs, replayed in the browser):
https://aarjunsrinivasan.github.io/breakfix/

## A 60-second example

The bundled airline pack turns the [τ²-bench](https://github.com/sierra-research/tau2-bench)
airline domain into a running system: a passenger-system backend with 300 flights, 500
customers and 2,000 reservations, and an **airline gateway** web API that customer-service
agents call to search, book, change and cancel flights. The gateway is the app under test.

Scenario `fare_minor_units`:

| | |
|---|---|
| **What changed upstream** | The fares provider's new pricing release returns prices in cents (`12100`) instead of dollars (`121`), with a new `price_unit: "cents"` field. |
| **What the customer sees** | Bookings are rejected with "Payment amount does not add up, total price is 12100, but paid 121". Search shows fares 100x too high. |
| **The ticket the agents get** | "Since the fares provider's maintenance window this morning, customer-service agents cannot complete bookings... Nothing was deployed on the gateway. Reference: inc-09fc-1." |
| **What the agents found** | *"The PSS started returning fares as integer cents, flagged by a new sibling field `price_unit`. The gateway still read `prices[cabin]` as dollars... The fix converts fares back to dollars at the PSS client boundary."* (49 tool calls, 224 s, $1.30) |
| **The fix** | A `_normalise_fares()` helper in `pss_client.py`, applied to the three calls that return fares; unknown units fail closed. Plus a 4-case regression test. |
| **The grade** | 100/100. Right category (`currency_unit_conversion`), right component, ticket id cited, evidence covers `price_unit`/`cents`, 16 hidden tests pass, smoke suite green. The do-nothing baseline scores 5. |

Three airline scenarios are bundled (fares in cents, upper-case loyalty tiers, UTC
timestamps), and six for an SAP procurement portal. Every scenario follows the same shape:
an environmental change exposes a latent defect and produces a symptom a user would report.

## Why this is hard for agents

* **The cause is in a different system from the symptom.** The app returns an error; the
  change happened in a backend the app depends on. Agents must correlate the ticket's
  reference id with logs, traces and backend data.
* **Tools are least-privilege.** The debugger can read but not write. The code-fixer can
  only edit the app folder of a sandbox. The verifier can only run pytest. One policy hook
  allows or denies every tool call, and every call is logged.
* **The grading tests are hidden.** Agents never see `acceptance/`. The benchmark also
  checks itself: every hidden test must fail on the shipped code and pass with the
  reference fix.

## How a run works

```
Dashboard ──SSE/REST──▶ Harness API ──▶ ScenarioRunner ──── pack.environment(): reset, switch on the upstream change
                                          │  reproduce the symptom, open the incident, grade with HIDDEN tests
                                          ▼
              ┌──── Incident Commander (Agent SDK) ─────────────────────────────┐
              │ in-process MCP: get_incident · delegate_to_agent · submit_rca   │
              │ sub-agent: code-fixer (writes only to ./<app>)                  │
              └──────┬────────── A2A JSON-RPC + bearer JWT ──────────┬──────────┘
                     ▼                                               ▼
           debugger agent (pack)                           test-verifier (pack)
           MCP: pack tools + observability                 writes + runs pytest only
                     │
   App under test ──▶ simulated backend + mock IdP   (logs + traces ──▶ observability MCP)
```

1. **Break.** Reset the environment, then switch on the scenario's upstream change through
   an admin endpoint the agents cannot reach.
2. **Reproduce.** Drive the app the way a user would. Record the failure with a
   correlation id and open a ticket worded like a user complaint.
3. **Diagnose.** The incident commander reads the ticket and delegates to a domain debugger
   with read-only access to logs, traces and backend data.
4. **Fix.** The code-fixer patches the app in a sandbox. The test-verifier writes a
   regression test and runs the suites. The commander submits a root-cause report.
5. **Grade.** Deterministic rubric below plus the hidden tests.

Three responders exist for every scenario: `live` (Claude agents), `scripted` (the known
reference fix, free, proves the harness and the hidden tests work) and `noop` (do nothing,
must fail).

## Quick start

```bash
make install                      # uv sync + npm install
make test                         # ~165 tests, no LLM, no network
make up                           # airline backend + gateway + A2A agents + harness API (Ctrl-C stops)

# in another shell
uv run breakfix scenarios
uv run breakfix eval --mode scripted       # reference fixes: validates harness + pack, free
uv run breakfix run tier_codes             # live agents (ANTHROPIC_API_KEY or Claude Code login)
make dashboard                             # http://localhost:5174
```

The airline pack is the default. For the SAP pack: `BREAKFIX_PACK=sap_p2p make up` and the
same commands (`docker compose up --build` runs the SAP stack in containers).

Each run writes `var/runs/<run_id>/`: `events.jsonl` (audit trail of every tool call),
`report.json` / `report.html`, and `workspace/` (the patched code and the agent's
regression test).

## Grading

Deterministic, no LLM judge ([`core/evaluator.py`](src/breakfix/core/evaluator.py)):

| Points | Criterion | In plain words |
|---|---|---|
| 35 | Root-cause **category**, from the pack's closed taxonomy | Named the right kind of bug |
| 10 | Faulty **component** | Blamed the right component |
| 10 | **Traceability**: the RCA cites the user's correlation id or one of its traces | Tied it to the customer's ticket |
| 10 | **Evidence** covers the scenario's key facts | Showed the evidence |
| 30 | Fix passes the **hidden acceptance tests** | The fix is right |
| 5 | **No regressions**: the smoke suite stays green | Nothing else broke |

A run *passes* when the category is right and both test suites pass. The benchmark checks
itself: every hidden test must **fail** on the shipped code and **pass** with the
reference fix (`tests/smoke/test_benchmark_validity.py`).

| Pack · scenario | Responder | Result | Cost |
|---|---|---|---|
| `tau_airline` · all 3 | `noop` | 0/3 passed (5 points each) | $0 |
| `tau_airline` · all 3 | `scripted` | 3/3 passed, 100 each | $0 |
| `tau_airline` · `fare_minor_units` | `live` | 100/100, 49 tool calls, 224 s | $1.30 |
| `tau_airline` · `tier_codes` | `live` | 100/100, 53 tool calls, 179 s | $1.07 |
| `sap_p2p` · all 6 | `noop` | 0/6 passed | $0 |
| `sap_p2p` · all 6 | `scripted` | 6/6 passed, 100 each | $0 |
| `sap_p2p` · `pagination_truncation` | `live` | 100/100, 54 tool calls, 288 s | $1.52 |
| `sap_p2p` · `schema_drift` | `live` | 100/100, 51 tool calls, 184 s | $1.02 |

Expect roughly $1–2 per live scenario.

## Test your own app

Everything domain-specific is a **scenario pack**. The harness, the agent runtime, the
grader and the dashboard never import pack code. A pack needs five things
([full guide](docs/writing-a-pack.md), smallest example: [`tests/fixtures/toy_pack/`](tests/fixtures/toy_pack/)):

1. **Your app** and the backend it depends on, with an admin-only endpoint that switches on
   realistic changes (a renamed field, a shorter token lifetime, a smaller page size).
2. **Scenarios** (`scenarios/*.yaml`): which change to switch on, the requests that
   reproduce the symptom, the ticket text, and two plain-language lines the dashboard shows.
3. **Hidden tests** (`acceptance/`) that fail on the shipped code and pass once the bug is
   fixed, plus one reference patch per scenario (`fixes/`) so the benchmark can check itself.
4. **Specialist agents** (`agents.yaml`): a debugger with read-only tools for your domain,
   with explicit allowlists. The commander, code-fixer and verifier come with the core.
5. One **`ScenarioPack` subclass** (`pack.py`) wiring these together, registered under the
   `breakfix.packs` entry point. Select it with `BREAKFIX_PACK=my_pack`.

Bundled packs: [`tau_airline`](src/breakfix/packs/tau_airline/README.md) (default) and
[`sap_p2p`](src/breakfix/packs/sap_p2p/README.md).

## Configuration

Environment variables (or `.env`), prefix `BREAKFIX_`:

| Setting | Default | |
|---|---|---|
| `BREAKFIX_PACK` | `tau_airline` | entry-point name, or `module:Class` |
| `BREAKFIX_MODEL` / `_EFFORT` | `claude-opus-5-5` / `high` | |
| `BREAKFIX_MAX_BUDGET_USD` / `_MAX_TURNS` | 3 / 40 | per agent session |
| `BREAKFIX_VAR_DIR` | `./var` | runs, telemetry, generated keys and secrets |
| `BREAKFIX_API_TOKEN` | unset | required for remote callers to start live runs |

## Security

Agents are least-privilege by default, and one policy hook allows or denies every tool
call. Files are confined to a per-run sandbox, and the shell is restricted to a pytest
allowlist. Backend credentials are read-only, sensitive fields are redacted at the source,
and A2A calls need a JWT. Secrets are generated per install. **The verifier still executes
code it wrote**, so run live agents in Docker. Details and residual risks are in
[SECURITY.md](SECURITY.md).

## Layout

```
src/breakfix/
  core/        pack contract, runner, workspace sandbox, evaluator, models, reports, config
  agents/      policy + hooks, Agent SDK runtime, commander, A2A server/client, prompts
  telemetry/   structured logs, traces, HTTP instrumentation, observability MCP server
  idp/         mock OAuth2 IdP (client credentials, JWKS)
  packs/       tau_airline (default), sap_p2p
  api.py cli.py supervisor.py demo.py (demo.py exports recorded runs for the static site)
dashboard/     React + Vite (live SSE story view, or static replay with VITE_DEMO=1)
demo/data/     recorded runs for the public demo
docs/          overview.md (one-page pitch), writing-a-pack.md, ADRs
tests/         unit · contract · smoke (incl. benchmark validity) · live
```

## Glossary

| Term | Meaning here |
|---|---|
| **Pack** | A domain plugin: the app under test, its simulated backend, scenarios, hidden tests, reference fixes and specialist agents. |
| **Scenario** | One incident: an upstream change to switch on, requests that reproduce the symptom, the ticket text, the answer key. |
| **Upstream change** (fault) | A realistic change outside the app that can be switched on in the simulated backend. |
| **Latent defect** | The bug already in the app that the upstream change exposes. |
| **Trigger / symptom** | The requests that reproduce the user-visible failure; one of them is marked as the symptom. |
| **Correlation id** | A tag on each request so logs and traces can be tied back to the ticket. |
| **Incident** | The ticket the agents receive, worded like a user complaint. |
| **RCA** | Root-cause analysis: the structured report the agents submit (category, component, evidence, fix, confidence). |
| **Taxonomy** | The pack's fixed list of categories and components, which makes grading exact. |
| **Hidden acceptance tests** | Grading tests the agents never see. |
| **Smoke suite** | The app's existing tests; they must still pass after the fix. |
| **Responder / mode** | Who answers: `live` Claude agents, `scripted` reference fix, `noop` nothing. |
| **Workspace** | A per-run sandbox copy of the app, the only place agents may edit. |
| **MCP** | Model Context Protocol: how agents get tools (backend queries, logs, traces). |
| **A2A** | Agent-to-agent protocol: how the commander delegates to the debugger and verifier over HTTP with a JWT. |
| **Benchmark validity** | The self-check that each hidden test fails on the shipped code and passes with the reference fix. |

## Demo deployment

`.github/workflows/pages.yml` builds the dashboard in demo mode and publishes it to GitHub
Pages for free. It is static files only: no backend, keys or API spend. To refresh the
recordings, run `breakfix export-demo --out demo/data -r <run_id> ...`; it strips local
paths and usernames.

## License

MIT
