"""Airline pack: the tau2-bench airline domain as a service. A FastAPI gateway (the app under
test) exposes the customer-service agent's reservation tools on top of a passenger service
system (PSS) mock that holds the tau2-bench airline database."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict

from breakfix.agents.prompts import (
    UNTRUSTED_DATA,
    VERIFICATION_SCHEMA,
    context,
    diagnosis_schema,
    verifier_method,
)
from breakfix.core.models import CORE_CATEGORIES, Taxonomy
from breakfix.core.pack import ScenarioPack, ServiceSpec
from breakfix.core.secrets import get_secret

from .pss_mock.faults import CATALOG

HERE = Path(__file__).resolve().parent


class TauAirlineSettings(BaseSettings):
    """Env prefix ``BREAKFIX_AIRLINE_``. The backend also hosts the IdP, so it shares the
    core's default IdP port."""

    model_config = SettingsConfigDict(env_prefix="BREAKFIX_AIRLINE_", extra="ignore")

    backend_url: str = "http://127.0.0.1:8200"
    app_url: str = "http://127.0.0.1:8100"


DOMAIN_BRIEF = """\
"Airline gateway": the reservation API that the airline's customer-service agents (human
and AI) call to book, change and cancel flights.
  agent -> airline-gateway (FastAPI, Python) -> PSS, the passenger service system of record
  (REST under /v1: flights + fares, users + loyalty tier + payment methods, reservations)
The gateway also enforces airline policy: free checked bags by membership tier and cabin, and
the facts behind the 24-hour cancellation rule. The airline clock is US Eastern time, and
policy "now" is 2024-05-15 15:00 EST. Data comes from the tau2-bench airline domain.
Every request carries an x-correlation-id (shown to users on errors) and a W3C trace.
Telemetry from both services is queryable through the `observability` MCP tools.
"""

TESTING_MD = """\
# Testing against the in-process stack

`breakfix.packs.tau_airline.stack.make_stack` boots the PSS mock and the airline gateway
in-process (httpx ASGI transports: no network, deterministic tau2-bench data). The gateway
code loaded is `./airline_gateway` by default, or `./baseline/airline_gateway` with
`pytest --app baseline`.

```python
from breakfix.packs.tau_airline.stack import make_stack

async def test_example():                      # async tests run automatically
    async with make_stack(faults={"<fault_id>": {}}) as stack:
        r = await stack.tool("get_reservation_details", reservation_id="YAX4DR")
        assert r.status_code == 200
        r = await stack.gateway.get("/api/reservations/YAX4DR/baggage-allowance")
```

* `stack.gateway`  httpx client for the gateway: `POST /api/tools/<tool>` (JSON body = tool
                   arguments), `GET /api/reservations/<id>/baggage-allowance`,
                   `GET /api/reservations/<id>/cancellation-eligibility`, `GET /api/flights/search`
* `stack.tool(name, **args)`  shortcut for `POST /api/tools/<name>`
* `stack.pss`      httpx client for the PSS mock (REST under `/v1`, needs a bearer token)
* `stack.state_hash()`  hash of the PSS database after your calls
* `faults=`        simulate an upstream change (catalog provided to the test-verifier
                   separately)

Reference data (policy clock 2024-05-15 15:00 EST):
  users: chen_lee_6825 (gold), sofia_kim_7287 (silver), aarav_brown_5556 (regular)
  reservations: YAX4DR (gold, economy, 2 passengers), HXDUBJ (gold, economy, 1 passenger),
  OBUT9V (silver, economy), R37DI8 (booked 23.8 h before "now"), 6BL7WH (booked 26 h before),
  EHGLP3 (booked 10 days before)
  flights: HAT069 JFK->SEA, HAT023 JFK->SFO, available on 2024-05-20

Commands (run from the workspace root):
    uv run pytest tests_regression -q --app baseline
    uv run pytest tests_regression -q
    uv run pytest tests_smoke -q
"""

DEBUGGER_ROLE = """\
You are the Airline Integration Debugger, a senior engineer who knows airline reservation
systems (fares, loyalty tiers, booking time windows), REST integrations, time zones and
distributed tracing. You are called by an incident commander over A2A.
"""

DEBUGGER_METHOD = """\
## Method
1. Start from the correlation id: search_logs(correlation_id=...) across services, then
   find_traces / get_trace to see the cross-service call chain and the failing span.
2. Look at what the PSS actually returns with the pss tools (api_meta release notes,
   users, reservations, flights). Compare it with what the gateway code expects.
3. Read the relevant airline_gateway code to locate the defect. Distinguish the
   *environmental trigger* (what changed upstream) from the *latent defect* (why the
   gateway could not cope).
4. Be evidence-driven: every claim must cite a correlation id, trace id, log event, PSS
   response or file:line. Do not guess; say what you could not verify.
You are read-only. Work efficiently: aim for under 25 tool calls.
"""

VERIFIER_ROLE = """\
You are the Test & Verify agent. Given an incident, a diagnosis and a patched workspace,
you prove the fix with tests. You are called by an incident commander over A2A.
"""


def faults_md() -> str:
    lines = ["# Upstream change catalog (make_stack(faults=...))", ""]
    for spec in CATALOG.values():
        lines.append(f"- `{spec.id}`: {spec.summary}.")
    lines += [
        "",
        "Example: `make_stack(faults={'fares_minor_units': {}})`.",
        "Choose the change that matches the incident's environmental trigger.",
    ]
    return "\n".join(lines) + "\n"


class AirlineAdmin:
    """Upstream changes in the PSS mock, and a 'restart' of the gateway (drops its token)."""

    def __init__(self, backend: httpx.AsyncClient, app: httpx.AsyncClient, admin_token: str):
        self.backend, self.app = backend, app
        self.headers = {"x-admin-token": admin_token}

    async def reset(self) -> None:
        (await self.backend.post("/__reset", headers=self.headers)).raise_for_status()
        resp = await self.app.post("/__admin/reset", headers=self.headers)
        if resp.status_code not in (200, 404):  # 404: hooks disabled (e.g. external deploy)
            resp.raise_for_status()

    async def inject(self, fault_id: str, params: dict[str, Any]) -> None:
        r = await self.backend.post(
            "/__faults", json={"fault": fault_id, "params": params}, headers=self.headers
        )
        r.raise_for_status()

    async def aclose(self) -> None:
        await self.backend.aclose()
        await self.app.aclose()


def _port(url: str) -> str:
    return str(urlparse(url).port)


class TauAirlinePack(ScenarioPack):
    name = "tau_airline"
    root = HERE
    app_dirname = "airline_gateway"
    taxonomy = Taxonomy(
        categories=[*CORE_CATEGORIES, "currency_unit_conversion", "timezone_handling"],
        components=["airline_gateway", "pss", "identity_provider", "network", "unknown"],
    )
    domain_brief = DOMAIN_BRIEF
    mcp_servers = {"pss": "breakfix.packs.tau_airline.pss_mcp"}

    def __init__(self) -> None:
        self.settings = TauAirlineSettings()

    def app_url(self) -> str:
        return self.settings.app_url

    def environment(self) -> AirlineAdmin:
        return AirlineAdmin(
            httpx.AsyncClient(base_url=self.settings.backend_url, timeout=10),
            httpx.AsyncClient(base_url=self.settings.app_url, timeout=10),
            get_secret("admin-token"),
        )

    def services(self) -> list[ServiceSpec]:
        uv = [sys.executable, "-m", "uvicorn", "--log-level", "warning", "--factory"]
        s = self.settings
        return [
            ServiceSpec(
                "pss-mock",
                [*uv, f"{__package__}.pss_mock.app:create_app", "--port", _port(s.backend_url)],
                s.backend_url + "/health",
            ),
            ServiceSpec(
                "airline-gateway",
                [
                    *uv,
                    f"{__package__}.airline_gateway.app:create_app",
                    "--port",
                    _port(s.app_url),
                ],
                s.app_url + "/api/health",
                env={"GATEWAY_ENABLE_TEST_HOOKS": "true"},
            ),
        ]

    def agent_prompt(self, agent: str) -> str:
        ctx = context(self.domain_brief, self.app_dirname)
        if agent == "airline-debugger":
            return f"{DEBUGGER_ROLE}\n{ctx}\n{UNTRUSTED_DATA}\n{DEBUGGER_METHOD}"
        if agent == "test-verifier":
            return f"{VERIFIER_ROLE}\n{ctx}\n{UNTRUSTED_DATA}\n{verifier_method(self.app_dirname)}"
        raise KeyError(agent)

    def agent_output_schema(self, agent: str) -> dict[str, Any] | None:
        return {
            "airline-debugger": diagnosis_schema(self.taxonomy),
            "test-verifier": VERIFICATION_SCHEMA,
        }.get(agent)

    def workspace_files(self) -> dict[str, str]:
        return {"TESTING.md": TESTING_MD}

    def verifier_kit(self) -> dict[str, str]:
        return {"FAULTS.md": faults_md()}
