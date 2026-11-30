# ADR 0003: Deterministic, self-validating evaluation

**Status:** accepted · 2026-11-30

## Context
An agent harness is only useful if it can tell a good run from a bad one cheaply and
repeatably, and if its own verdicts can be trusted.

## Decision
- **Hidden oracle.** Each scenario has acceptance tests the agents never see, run against
  the agent-patched workspace. A fix counts only if those tests pass *and* the release-gate
  smoke suite stays green.
- **Closed taxonomy.** RCAs choose a category and component from enums, which makes
  diagnosis grading exact. Free-text quality is measured with cheap proxies: traceability
  to the correlation or trace id, and keyword coverage. An LLM judge can be added later for
  narrative quality, but it is not on the critical path.
- **Benchmark validity in CI.** For every scenario, the hidden test must *fail* on the
  shipped code and *pass* with the reference fix (`tests/smoke/test_benchmark_validity.py`).
- **Calibration responders.**
  - `scripted` applies the reference fix and should score 6/6 at 100.
  - `noop` does nothing and should score 0/6.
  - Both run with no LLM. They prove that the pipeline (reset, inject, reproduce, grade)
    is sound before any money is spent on live runs.
- **Reproducibility.** Each run resets SAP data and faults, restarts the BFF's cached
  session state (a guarded test hook), and clears telemetry. Triggers use deterministic
  correlation ids. A run whose symptom does not reproduce is marked `invalid`, never graded.

## Consequences
- Regressions in agents, prompts, models or tools show up as score deltas on a fixed suite.
- Adding a scenario takes four artefacts: a fault (or data condition), a YAML scenario, a
  hidden acceptance test and a reference patch. CI rejects it if the test doesn't
  discriminate.
