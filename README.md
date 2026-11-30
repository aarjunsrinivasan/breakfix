# breakfix

**Break an environment, let AI agents fix it, grade them with hidden tests.**

breakfix injects a realistic environment change into a running system (an upstream API
renames a field, a gateway lowers its page size, a token expires sooner). The change
exposes a latent bug, and a user-visible symptom is reproduced. A team of Claude agents
then finds the root cause, writes the fix and proves it with a regression test. breakfix
grades the result deterministically, with **hidden** acceptance tests the agents never see.

Domains plug in as **scenario packs**. The bundled pack is an SAP procure-to-pay app
([`sap_p2p`](src/breakfix/packs/sap_p2p/README.md)); writing your own is
[one class and some YAML](docs/writing-a-pack.md).

**Live demo:** recorded runs, replayed in the browser → `https://aarjunsrinivasan.github.io/breakfix/`

Built on the Claude Agent SDK, MCP (tool servers) and A2A (agent-to-agent JSON-RPC with
OAuth2).

```
Dashboard ──SSE/REST──▶ Harness API ──▶ ScenarioRunner ──── pack.environment(): reset, inject fault
                                          │  reproduce symptom, open incident, grade with HIDDEN tests
                                          ▼
              ┌──── Incident Commander (Agent SDK) ─────────────────────────────┐
              │ in-process MCP: get_incident · delegate_to_agent · submit_rca   │
              │ sub-agent: code-fixer (writes only to ./<app>)                  │
              └──────┬────────── A2A JSON-RPC + bearer JWT ──────────┬──────────┘
                     ▼                                               ▼
           diagnosing agent (pack)                         test-verifier (pack)
           MCP: pack tools + observability                 writes + runs pytest only
                     │
   App under test ──▶ simulated backend + mock IdP   (logs + traces ──▶ observability MCP)
```

## Quick start

```bash
make install                      # uv sync + npm install
make test                         # ~140 tests, no LLM, no network
make up                           # pack services + A2A agents + harness API (Ctrl-C stops)

# in another shell
uv run breakfix scenarios
uv run breakfix eval --mode scripted       # reference fixes: validates harness + pack, free
uv run breakfix run schema_drift           # live agents (ANTHROPIC_API_KEY or Claude Code login)
make dashboard                             # http://localhost:5174
```

Each run writes `var/runs/<run_id>/`: `events.jsonl` (audit trail of every tool call),
`report.json` / `report.html`, and `workspace/` (the patched code and the agent's
regression test).

## Grading

Deterministic, no LLM judge ([`core/evaluator.py`](src/breakfix/core/evaluator.py)):

| Points | Criterion |
|---|---|
| 35 | Root-cause **category**, from the pack's closed taxonomy |
| 10 | Faulty **component** |
| 10 | **Traceability**: the RCA cites the user's correlation id or one of its traces |
| 10 | **Evidence** covers the scenario's key facts |
| 30 | Fix passes the **hidden acceptance tests** |
| 5 | **No regressions**: the smoke suite stays green |

A run *passes* when the category is right and both test suites pass. The benchmark checks
itself: every hidden test must **fail** on the shipped code and **pass** with the
reference fix (`tests/smoke/test_benchmark_validity.py`).

| Responder (`sap_p2p`) | Result | Cost |
|---|---|---|
| `noop` | 0/6 passed (5 points each) | $0 |
| `scripted` (reference fix) | 6/6 passed, 100 each | $0 |
| `live` · `pagination_truncation` | 100/100, 54 tool calls, 288 s | $1.52 |
| `live` · `schema_drift` | 100/100, 51 tool calls, 184 s | $1.02 |

The other four scenarios have not been run live yet; expect roughly $1–2 per scenario.

## Configuration

Environment variables (or `.env`), prefix `BREAKFIX_`:

| Setting | Default | |
|---|---|---|
| `BREAKFIX_PACK` | `sap_p2p` | entry-point name, or `module:Class` |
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
  packs/       sap_p2p (bundled example pack)
  api.py cli.py supervisor.py demo.py
dashboard/     React + Vite (live SSE timeline, or static replay with VITE_DEMO=1)
demo/data/     recorded runs for the public demo
docs/          ADRs, writing-a-pack.md
tests/         unit · contract · smoke (incl. benchmark validity) · live
```

## Demo deployment

`.github/workflows/pages.yml` builds the dashboard in demo mode and publishes it to GitHub
Pages for free. It is static files only: no backend, keys or API spend. To refresh the
recordings, run `breakfix export-demo --out demo/data -r <run_id> ...`; it strips local
paths and usernames.

## License

MIT
