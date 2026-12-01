# breakfix: system design

## The story

An airline runs a booking system. Behind it sits a passenger-system backend that stores
flights, fares, customers and reservations. In front of it sits an **airline gateway**, the
web service that customer-service staff use to search, book and cancel flights.

One morning the backend team ships a new pricing release. Fares now arrive in cents
(`12100`) instead of dollars (`121`). Nobody touched the gateway, but it still reads the
numbers as dollars. Bookings start failing with "total price is 12100, but paid 121". A
support ticket arrives: *"Since the maintenance window this morning, agents cannot complete
bookings. Reference: inc-09fc-1."*

breakfix recreates that morning on demand. It runs the system, makes the upstream change,
confirms the customer sees the failure, and hands the ticket to a team of Claude agents.
The agents must find the cause, fix the code, write a test that proves the fix, and explain
what happened. breakfix then grades them with tests the agents never saw.

In the recorded run, the agents traced the ticket id through the logs to the new
`price_unit: "cents"` field, added a conversion at the point where the gateway reads from
the backend, and wrote a four-case regression test. They scored 100/100 for $1.30 in under
four minutes.

The same machinery runs six SAP procurement scenarios and two more airline ones (upper-case
loyalty tiers, timestamps switched to UTC).

## The big picture

```mermaid
flowchart TB
    subgraph Harness["breakfix harness"]
        Runner["Scenario runner<br/>break · reproduce · grade"]
        API["Harness API<br/>REST + live event stream"]
        Dash["Dashboard<br/>live view or recorded replay"]
    end

    subgraph System["System under test"]
        App["App under test<br/>airline gateway / SAP portal"]
        Backend["Simulated backend<br/>passenger system / SAP<br/>+ login service"]
        Telemetry[("Logs and traces<br/>tagged with ticket ids")]
    end

    subgraph Agents["Agent team (Claude)"]
        Cmd["Incident commander<br/>lead agent"]
        Fixer["Code fixer<br/>edits app copy only"]
        Debug["Debugger<br/>read-only"]
        Verify["Test verifier<br/>writes and runs tests"]
    end

    subgraph Tools["Read-only data tools (MCP)"]
        ObsT["Logs and traces"]
        DomT["Backend records<br/>personal data removed"]
    end

    Runner -- "1. switch on upstream change" --> Backend
    Runner -- "2. send customer requests" --> App
    App --> Backend
    App --> Telemetry
    Backend --> Telemetry
    Runner -- "3. ticket" --> Cmd
    Cmd -- "sub-agent" --> Fixer
    Cmd -- "network call, signed token" --> Debug
    Cmd -- "network call, signed token" --> Verify
    Debug --> ObsT
    Debug --> DomT
    Cmd --> ObsT
    ObsT --> Telemetry
    DomT --> Backend
    Cmd -- "4. root-cause report" --> Runner
    Runner -- "5. hidden tests + score" --> API
    API --> Dash
```

## One run, five phases

| Phase | What happens | Who does it |
|---|---|---|
| **Break** | Reset everything to a clean state, then switch on the scenario's upstream change through an admin endpoint the agents cannot reach. The bug is already in the app code. The change only exposes it, as in real life. | Scenario runner |
| **Reproduce** | Send the requests a customer would send. Each one carries a ticket-style reference id. If the failure doesn't appear, the run is marked invalid and isn't scored. | Scenario runner |
| **Diagnose** | The commander reads the ticket and asks the debugger to investigate. The debugger follows the reference id through logs, traces and backend records, then returns a structured diagnosis. | Commander, debugger |
| **Fix** | The code fixer edits a private copy of the app. The test verifier writes a regression test and runs it. The commander files a root-cause report. | Commander, fixer, verifier |
| **Grade** | Run the hidden tests against the patched copy, re-run the agents' own test, score the report, and write the full record to disk. | Scenario runner |

Every step is written to a per-run event log. The dashboard streams that log live, and the
public demo replays recorded runs from it.

## The agent team

| Agent | Job | Can read | Can change | How it's reached |
|---|---|---|---|---|
| Incident commander | Leads, decides who works next, files the report | The app copy, logs and traces | Nothing | Runs inside the harness |
| Debugger | Finds the cause | The app copy, logs, traces, backend records | Nothing | Separate service, called over the network |
| Code fixer | Patches the bug | The app copy | Only the app folder of its copy | Sub-agent of the commander |
| Test verifier | Proves the fix | The app copy, a testing guide | Only the regression-test folder; may run pytest and nothing else | Separate service, called over the network |

All agents are built with the Claude Agent SDK. Each session has a cap of 40 turns and
$3.

## How agents get information

Agents never query databases or servers directly. They use small read-only tool servers
built on the Model Context Protocol (MCP):

- **Logs and traces:** search logs by reference id, open a full request trace, list errors.
- **Backend records:** look up a flight, reservation or customer (airline), or an SAP
  purchase order. The server removes emails, addresses, birth dates and card numbers before
  any agent sees them. It also checks every input and logs in with a read-only account.

Debugger and verifier are independent services because in a real company another team would
own them. They publish what they can do (an "agent card") and accept work only with a
signed token from the login service. The code fixer works in the same sandbox as the
commander, so it is a sub-agent with no network hop.

## Safety by default

- **Deny unless allowed.** One policy function approves or rejects every tool call, for
  every agent. Anything not on an agent's list is refused, and the refusal is logged.
- **Write only where your job is.** File paths are resolved before checking, so `..` and
  symlinks can't escape the folder. Files that look like secrets are always blocked.
- **No general shell.** The verifier may run pytest only. Shell tricks such as `;`, `|` and
  `$()`, and pytest options that load outside code, are refused.
- **The answers stay hidden.** Hidden tests, reference fixes and the admin password are
  outside every agent's reach. The tests run without the API key in their environment.
- **Budgets.** Each agent session has turn and dollar limits, and each run has a 20-minute
  timeout.

The limits are spelled out in [SECURITY.md](../SECURITY.md). The policy check is not an
operating-system sandbox, and the verifier runs test code that an agent wrote. Live runs
belong in Docker or a VM.

## How results are graded

No AI judge. The score is out of 100:

| Points | Check |
|---|---|
| 35 | Named the right kind of cause, from a fixed list |
| 10 | Blamed the right part of the system |
| 10 | Cited the ticket's reference id or one of its traces |
| 10 | The report covers the scenario's key facts |
| 30 | The fix passes the hidden tests |
| 5 | Nothing else broke (smoke tests) |

A run **passes** when the cause is right and both test suites pass.

The benchmark also checks itself. Every hidden test must fail on the shipped code and pass
with a known-good fix, and CI enforces this. Two control responders run before any money is
spent on agents:

- **`noop`** does nothing. It must fail (it scores 5).
- **`scripted`** applies the known-good fix. It must score 100.

breakfix also re-runs the regression test the agents wrote. That test must fail on the
original code and pass on the fix, which catches tests that prove nothing.

## Does a team beat a single agent?

Each scenario can be answered three ways:

- **`live`:** a lead agent decides who works next.
- **`pipeline`:** plain code fixes the order and sends failed fixes back, up to twice.
- **`solo`:** one agent does everything.

Three airline scenarios, one run each, recorded 2026-12-01:

| Model | Design | Passed | Mean score | Total cost |
|---|---|---|---|---|
| Opus 5.5 | Lead agent | 3/3 | 100 | $2.98 |
| Opus 5.5 | Fixed order | 3/3 | 100 | $2.07 |
| Opus 5.5 | One agent | 3/3 | 100 | $1.35 |
| Haiku 5.5 | Lead agent | 3/3 | 100 | $0.19 |
| Haiku 5.5 | Fixed order | 3/3 | 96.7 | $0.19 |
| Haiku 5.5 | One agent | 2/3 | 88.3 | $0.07 |

- **On a strong model, the simplest design wins.** All three designs scored 100, and the
  single agent cost 55% less.
- **On a smaller model, structure pays.** The single agent fixed every bug but named the
  wrong cause once. The lead agent was the only design with a perfect score.
- **The sample is small.** Three scenarios, one run each. Repeated runs and the SAP pack
  are next.

## Key design decisions

| Decision | Why | Record |
|---|---|---|
| Data access through MCP tool servers, peer agents over A2A, the fixer as a sub-agent | Match the mechanism to who owns the component and how much it's trusted | [ADR 0001](adr/0001-mcp-vs-a2a-boundaries.md) |
| Least privilege in layers: identity, removing personal data at the source, one policy authority, sandbox, service tokens, budgets | No single control has to be perfect | [ADR 0002](adr/0002-agent-least-privilege.md) |
| Hidden tests plus a fixed list of causes, no AI judge, with a self-checking benchmark | Scores you can reproduce and trust | [ADR 0003](adr/0003-evaluation-design.md) |
| New domains plug in as "packs" | The harness doesn't change. A pack brings an app, a fake backend, scenarios and hidden tests | [writing-a-pack.md](writing-a-pack.md) |

## Where things live

| Part | Path |
|---|---|
| Run lifecycle and grading | `src/breakfix/core/runner.py`, `core/evaluator.py` |
| Agents, policy and the network protocol between agents | `src/breakfix/agents/` |
| Logs, traces and the observability tool server | `src/breakfix/telemetry/` |
| Airline and SAP packs | `src/breakfix/packs/` |
| Harness API and dashboard | `src/breakfix/api.py`, `dashboard/` |
