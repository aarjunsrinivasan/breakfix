# Writing a scenario pack

A **pack** is everything domain-specific: the app under test, the simulated environment,
the incidents, the hidden grading tests and the specialist agents. The core (runner,
policy, agents runtime, grader, API, dashboard) never imports pack code. It only talks to
the `ScenarioPack` class in [`src/breakfix/core/pack.py`](../src/breakfix/core/pack.py).

The smallest complete example is the toy pack used by the tests:
[`tests/fixtures/toy_pack/`](../tests/fixtures/toy_pack/). Full examples are
[`src/breakfix/packs/sap_p2p/`](../src/breakfix/packs/sap_p2p/) and
[`src/breakfix/packs/tau_airline/`](../src/breakfix/packs/tau_airline/) (an existing
benchmark's domain, graded by replaying its reference actions).

## Layout

```
my_pack/
  pack.py            class MyPack(ScenarioPack)
  agents.yaml        specialist agents + allowlists (merged over the core roles)
  <app>/             source of the app under test (copied into every run workspace)
  scenarios/*.yaml   incidents
  acceptance/        HIDDEN tests + test_smoke.py + pytest.ini
  fixes/*.patch      one reference fix per scenario
```

## 1. The pack class

```python
class MyPack(ScenarioPack):
    name = "my_pack"
    root = Path(__file__).parent
    app_dirname = "orders_api"  # folder under root, and in the workspace
    taxonomy = Taxonomy(
        categories=[*CORE_CATEGORIES, "idempotency"],  # what an RCA may name as the cause
        components=["orders_api", "payments", "network"],
    )
    domain_brief = "orders-api (FastAPI) -> payments provider (REST) ..."
    mcp_servers = {"payments": "my_pack.payments_mcp"}  # optional extra stdio MCP servers

    def app_url(self) -> str: ...  # where trigger requests go
    def environment(self) -> EnvironmentAdmin: ...  # reset() / inject(fault, params) / aclose()
    def services(self) -> list[ServiceSpec]: ...  # processes `breakfix up` starts

    # ServiceSpec(name, argv, health_url, env={...}): env switches on harness-only hooks

    # optional
    def agent_prompt(self, agent: str) -> str: ...  # system prompts of your A2A agents
    def agent_output_schema(self, agent: str) -> dict | None: ...
    def workspace_files(self) -> dict[str, str]: ...  # e.g. TESTING.md for the verifier
    def verifier_kit(self) -> dict[str, str]: ...  # e.g. the fault catalog
```

`agents/prompts.py` has reusable pieces (`context`, `diagnosis_schema`,
`VERIFICATION_SCHEMA`, `verifier_method`, `UNTRUSTED_DATA`).

## 2. Agents

`agents.yaml` declares the specialists. The commander and the code-fixer come from
`agents/core_agents.yaml`; the commander delegates to every `transport: a2a` agent you
declare. `{workspace}` and `{app_dir}` are substituted per run.

Give each specialist a `role` so breakfix knows its job. A pack needs exactly one
`role: diagnoser` (finds the root cause) and may have one `role: verifier` (writes the
regression test). The order of agents in the file does not matter.

```yaml
agents:
  payments-debugger:
    role: diagnoser
    description: Diagnoses payment integration failures.
    transport: a2a
    port: 9111
    builtin_tools: [Read, Grep, Glob]
    mcp_tools: {payments: ["*"], observability: ["*"]}
    read_roots: ["{workspace}"]
```

Only grant what the agent needs. The policy denies everything else.

## 3. Scenarios

```yaml
id: double_charge
title: Customers charged twice on retry
severity: P1
upstream_change: "The payments provider started timing out, then completing the charge anyway."
customer_impact: "A customer who retries an order is charged twice."
faults: [{id: payment_timeout_then_success, params: {delay_ms: 3000}}]
trigger:
  - {method: POST, path: /orders, json: {sku: A1}, expect_status: 201, symptom: true}
report: "Two charges for one order. Reference: {correlation_id}."
expected: {category: idempotency, component: orders_api, evidence_keywords: [Idempotency-Key]}
acceptance: test_double_charge.py
reference_fix: double_charge.patch
```

A scenario models an **environmental change** that exposes a **latent defect** in the app.
`category` and `component` must come from your taxonomy, which is checked when the
scenarios load. `upstream_change` and `customer_impact` are optional one-liners in plain
language; the dashboard and the README show them, and agents may see them too, so they
must describe the symptom and the outside change, never the root cause or the fix.

## 4. Hidden tests

Hidden tests import the app copy under test from `BREAKFIX_APP_PATH` (use
`breakfix.core.loader.load_package_from`). Agents never see `acceptance/`. Then check that
the benchmark is valid:

```bash
BREAKFIX_PACK=my_pack breakfix up                 # in one shell
BREAKFIX_PACK=my_pack breakfix eval --mode scripted   # every reference fix must pass
BREAKFIX_PACK=my_pack breakfix eval --mode noop --expect-fail
```

Copy `tests/smoke/test_benchmark_validity.py` for your pack. It asserts that every hidden
test fails on the shipped code and passes with the reference fix.

## 5. Register it

```toml
[project.entry-points."breakfix.packs"]
my_pack = "my_pack.pack:MyPack"
```

`breakfix packs` lists installed packs. Select one with `BREAKFIX_PACK=my_pack`, or pass
`module:Class` during development.
