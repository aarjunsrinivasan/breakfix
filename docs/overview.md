# breakfix in one page

*For reviewers who want to know what this is, what it shows, and what is new, without
reading the code.*

## The problem

Most agent benchmarks test one skill in isolation: write a function, answer a question,
follow a conversation policy. Real on-call work is different. A customer reports a symptom
in one system, the cause is a change in another system, nothing was deployed, and the
engineer has to read logs and traces, query backends, change code, prove the fix with a
test and write up what happened, all with limited permissions.

breakfix measures exactly that. It is a harness, not a model: it runs any Claude-based
agent team against incidents in a running system and grades the outcome.

## What a run looks like

1. **Break.** A realistic change is switched on in a backend the app depends on. For the
   airline pack: the fares provider starts returning cents instead of dollars.
2. **Reproduce.** The harness books a flight the way a customer-service agent would. The
   gateway rejects it: "Payment amount does not add up, total price is 12100, but paid 121".
   The request carries a correlation id, and a ticket is opened in a user's words.
3. **Diagnose.** An incident commander agent reads the ticket. It delegates to a debugger
   that can only read: logs, traces, and the backend data behind a redacting tool server.
4. **Fix.** A code-fixer sub-agent patches the gateway inside a sandbox. A test-verifier
   agent writes a regression test, runs it on the shipped code (it fails) and the patched
   code (it passes), then runs the smoke suite.
5. **Grade.** A fixed rubric scores the report against an answer key, and hidden tests the
   agents never saw exercise the broken flow against the patched code.

The recorded live run of this scenario scored 100/100 in 224 seconds, 49 tool calls and
$1.30. The do-nothing baseline scores 5. The dashboard replays it step by step:
https://aarjunsrinivasan.github.io/breakfix/

## What is different about it

* **Deterministic grading, no AI judge.** Six criteria, 100 points. Category and component
  come from a closed list, traceability is a string match on the ticket's id, and 35 of the
  points are tests. Two people grading the same run get the same score.
* **The benchmark checks itself.** Every hidden test must fail on the shipped code and pass
  with a reference fix. A scenario that does not meet both is rejected by the test suite.
* **Least-privilege agents, audited.** One policy hook decides every tool call from
  per-agent allowlists; denials are recorded. The debugger cannot write, the fixer can only
  write inside the app folder, the verifier can only run pytest.
* **Real multi-agent plumbing.** The commander talks to the specialists over the A2A
  protocol with JWT bearer tokens, and the specialists get tools over MCP. The same
  structure a production incident team would have.
* **Domains plug in.** The harness never imports domain code. A pack is one Python class,
  some YAML, hidden tests and reference patches. Two are bundled: an airline customer
  service system built on the τ²-bench airline data, and an SAP procurement portal.

## Results so far

| Pack · scenario | Responder | Score | Cost |
|---|---|---|---|
| airline · fare_minor_units | Claude agents | 100/100 | $1.30 |
| airline · tier_codes | Claude agents | 100/100 | $1.07 |
| SAP · pagination_truncation | Claude agents | 100/100 | $1.52 |
| SAP · schema_drift | Claude agents | 100/100 | $1.02 |
| any | reference fix | 100/100 | $0 |
| any | do nothing | 5/100 | $0 |

## Where to look

* The story of a run: the dashboard, or `var/runs/<run_id>/report.html` after a local run.
* The grader: `src/breakfix/core/evaluator.py`.
* The tool policy: `src/breakfix/agents/policy.py`, `docs/adr/0002-agent-least-privilege.md`.
* The protocol boundaries: `docs/adr/0001-mcp-vs-a2a-boundaries.md`.
* Adding your own app: `docs/writing-a-pack.md`.
