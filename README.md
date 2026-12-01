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

Five responders exist for every scenario:

* `live`: the incident commander described above, a lead agent that decides who works next.
* `pipeline`: the same specialist agents, but plain Python decides the order, reruns the
  tests itself and sends failures back to the fixer (at most twice). No lead agent.
* `solo`: one agent does the whole job. The baseline the team designs must beat.
* `scripted`: applies the known reference fix. Free. Proves the harness and hidden tests work.
* `noop`: does nothing and must fail.

`live`, `pipeline` and `solo` exist to answer one question with data: does a lead agent
earn its extra cost? In every mode breakfix also reruns the agents' own regression test
(it must fail on the original code and pass on the fix). That result is reported, not scored.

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

## Results: does a team of agents beat one agent?

Same three airline breaks, three ways to organise the agents, two models. Each run started
from a clean reset, switched on the same upstream change and confirmed the same customer
symptom before any agent saw the ticket. Recorded 2026-12-01, one run per scenario.

| Model | Design | Passed | Mean score | Total cost | Avg time | Avg tool calls | Fixer retries |
|---|---|---|---|---|---|---|---|
| Opus 5.5 | Lead agent (`live`) | 3/3 | 100 | $2.98 | 176 s | 47 | – |
| Opus 5.5 | Fixed order (`pipeline`) | 3/3 | 100 | $2.07 | 122 s | 35 | 0 |
| Opus 5.5 | One agent (`solo`) | 3/3 | 100 | **$1.35** | **92 s** | 27 | – |
| Haiku 5.5 | Lead agent (`live`) | **3/3** | **100** | $0.19 | 286 s | 74 | – |
| Haiku 5.5 | Fixed order (`pipeline`) | 3/3 | 96.7 | $0.19 | 274 s | 66 | 3 |
| Haiku 5.5 | One agent (`solo`) | 2/3 | 88.3 | $0.07 | 92 s | 35 | – |

**Every one of the 18 runs fixed the bug.** All passed the hidden tests and kept the rest of
the system working. All 18 regression tests the agents wrote were genuine: breakfix re-ran
each one, and each failed on the original code and passed on the fix. The differences are
in how well the agents *explained* the cause and what it cost:

* **With a strong model, the simplest design wins.** On Opus all three designs scored 100.
  One agent working alone was cheapest (55% less than the lead-agent team) and fastest.
* **With a smaller model, structure starts to pay.** Haiku working alone fixed
  `utc_timestamps` but named the wrong cause, so it failed that scenario. In the fixed-order
  design, breakfix's own test runs sent two fixes back to the fixer, and both then passed.
  The lead agent was the only perfect design on Haiku; it checks the debugger's diagnosis
  against the code, where the fixed-order design copied a wrong component into its report
  (−10 on `tier_codes`).
* **The team costs time.** On Haiku the team designs took about 3x as long as one agent.

What this does not show yet: three scenarios and one run each is a small sample, and
these airline breaks are easy enough that every design could fix them. The SAP pack and
repeated runs are next. Costs are as reported by the Claude Agent SDK.

Reproduce: `breakfix eval --mode live|pipeline|solo`. For the Haiku rows set
`BREAKFIX_MODEL=claude-haiku-5-5` for both `breakfix up` and `breakfix eval`: the debugger
and tester are separate servers and read the model when they start. Each run's full record (every tool call, the diff, the test output) is
in `var/runs/<run_id>/`.

## Bring your own app

You can point breakfix at your own app to find out whether AI agents can fix the kind of
bug your team actually gets. You package your app as a **pack**. The airline pack is
the example to copy: [`src/breakfix/packs/tau_airline/`](src/breakfix/packs/tau_airline/).

### Is your app a fit?

Your app is a good fit if all of these are true:

* **It is a Python web app.** The agents prove their fix with pytest, and the hidden tests
  import your app's code directly. The bundled apps use FastAPI, and breakfix's
  logging and tracing helpers are written for FastAPI.
* **It depends on another system you can imitate.** That could be a supplier's API, a
  payments provider or an internal service. breakfix needs a stand-in for that system
  that it can reset and change on command. It never touches your real one.
* **You know of a bug your app would hit if that system changed.** For example, a field
  gets renamed, prices switch to cents, timestamps switch to UTC, or a token expires
  sooner. Every scenario needs one of these.

### What you need

| You need | In the airline pack | Effort |
|---|---|---|
| **Your app**, copied into the pack folder. Each run gives the agents their own copy to edit. | `airline_gateway/` | Copy it in |
| **A fake version of the system your app depends on**, with two admin-only endpoints: one to reset its data and one to switch on a change. The agents never get the admin password. | `pss_mock/` (`/__reset`, `/__faults`; the changes are listed in `faults.py`) | Usually the biggest job |
| **Logging and tracing in your app.** Add a few lines so every request carries a reference id (a *correlation id*) that shows up in the logs. That is how the agents link the customer's ticket to what happened. | `airline_gateway/app.py` calls `instrument_app`, `configure_logging` and `configure_tracing`; outgoing calls go through `traced_request` | About 10 lines |
| **Read-only tools for the debugging agent**, so it can look up records in the fake system. This is a small MCP (Model Context Protocol) server. Leave personal data out. | `pss_mcp.py` | About 175 lines |
| **One file per scenario**: which change to switch on, the requests that show the bug, the ticket text, and the right answer. | `scenarios/tier_codes.yaml` | Short YAML file |
| **Hidden tests** that fail on your current code and pass once the bug is fixed. The agents never see them. Also your current tests, to check nothing else broke. | `acceptance/test_tier_codes.py`, `acceptance/test_smoke.py` | Like normal tests |
| **Your own fix for each scenario**, as a patch. breakfix uses it to check that the hidden tests can actually be passed. | `fixes/tier_codes.patch` | Your fix as a diff |
| **A `pack.py`** that ties it all together: where your app runs, how to start it and the fake system, how to reset and switch on changes, and the list of possible root causes the agents may pick from. | `pack.py` (`TauAirlinePack`, `AirlineAdmin`) | About 200 lines, including agent prompts |

### What you bring at run time

* An `ANTHROPIC_API_KEY`, or a Claude Code login. Budget about $1–2 per scenario on
  Opus. Haiku costs a few cents.
* Python 3.12+, [uv](https://docs.astral.sh/uv/) and Node.js (Node.js only for the
  dashboard).
* Docker, strongly recommended for live runs, because the agents run the tests they write
  ([SECURITY.md](SECURITY.md)).

### Steps, in order

```bash
# 1. Register your pack in pyproject.toml so breakfix can find it
#    [project.entry-points."breakfix.packs"]
#    my_pack = "my_pack.pack:MyPack"
uv run breakfix packs                                   # your pack should be listed

# 2. Start your app, the fake system and the agents
BREAKFIX_PACK=my_pack uv run breakfix up

# 3. In another shell, check the scenarios themselves (free, no AI)
BREAKFIX_PACK=my_pack uv run breakfix eval --mode scripted         # your fixes must score 100
BREAKFIX_PACK=my_pack uv run breakfix eval --mode noop --expect-fail  # doing nothing must fail

# 4. Let the agents try
BREAKFIX_PACK=my_pack uv run breakfix run <scenario>
```

If step 3 fails, the problem is the scenario, not the agents. Usually a hidden test
already passes on the broken code, or your fix does not make it pass. Get step 3 green
before you spend money on step 4. Copy
[`tests/smoke/test_benchmark_validity.py`](tests/smoke/test_benchmark_validity.py) to run
this check in CI.

### What you get back

For every run, `var/runs/<run_id>/` contains:

* **The score out of 100** and why (`report.json`, `report.html`): did the agents name the
  right cause, blame the right part of the system, cite the ticket, fix the bug, and keep
  everything else working.
* **The agents' patch and the regression test they wrote** (`workspace/`). breakfix
  re-runs that test to check it fails on your original code and passes on the fix.
* **Every step the agents took** (`events.jsonl`): each tool call, what it returned and
  what it cost. The dashboard (`make dashboard`) plays it back.

Full reference for each file: [docs/writing-a-pack.md](docs/writing-a-pack.md). The toy
pack in [`tests/fixtures/toy_pack/`](tests/fixtures/toy_pack/) is the minimum that loads;
it has no fake system or logging, so start from the airline pack instead.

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
docs/          overview.md (one-page pitch), SYSTEM_DESIGN.md, writing-a-pack.md, ADRs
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
