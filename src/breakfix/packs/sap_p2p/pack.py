"""SAP procure-to-pay pack: a FastAPI portal BFF on top of an S/4HANA-shaped OData mock."""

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

from .sap_mock.faults import CATALOG

HERE = Path(__file__).resolve().parent


class SapPackSettings(BaseSettings):
    """Env prefix ``BREAKFIX_SAP_``."""

    model_config = SettingsConfigDict(env_prefix="BREAKFIX_SAP_", extra="ignore")

    backend_url: str = "http://127.0.0.1:8200"
    app_url: str = "http://127.0.0.1:8100"


DOMAIN_BRIEF = """\
"Procurement Portal": a purchase-to-pay web app.
  browser -> portal-bff (FastAPI, Python) -> SAP S/4HANA OData APIs (+ OAuth2 IdP)
SAP services used: API_PURCHASEORDER_PROCESS_SRV, API_MATERIAL_STOCK_SRV, API_PRODUCT_SRV,
API_MATERIAL_DOCUMENT_SRV (goods receipts, CSRF-protected writes),
API_SUPPLIERINVOICE_PROCESS_SRV, API_BUSINESS_PARTNER.
Every request carries an x-correlation-id (shown to users on errors) and a W3C trace.
Telemetry from both services is queryable through the `observability` MCP tools.
"""

TESTING_MD = """\
# Testing against the in-process stack

`breakfix.packs.sap_p2p.stack.make_stack` boots the SAP S/4 mock and the portal BFF
in-process (httpx ASGI transports - no network, deterministic data). The BFF code loaded is
`./portal_bff` by default, or `./baseline/portal_bff` with `pytest --app baseline`.

```python
from breakfix.packs.sap_p2p.stack import make_stack

async def test_example():                      # async tests run automatically
    async with make_stack(faults={"<fault_id>": {<params>}}) as stack:
        r = await stack.bff.get("/api/purchase-orders/4500000001/three-way-match")
        assert r.status_code == 200
```

* `stack.bff`  - httpx client for the portal BFF (`/api/...`)
* `stack.sap`  - httpx client for the SAP mock (OData under `/sap/opu/odata/sap/...`)
* `faults=`    - simulate an environment condition in SAP (catalog provided to the
                 test-verifier separately).

Reference data: PO 4500000001 (3 lines, fully matched), 4500000002 (12 lines),
4500000003 (fasteners ordered in BOX, 1 BOX = 100 EA), 4500000004 (open, nothing received).
Materials: NM-LIDAR-360, NM-CAM-8MP, NM-BATT-MOD-48, NM-FASTENER-M6, ...

Commands (run from the workspace root):
    uv run pytest tests_regression -q --app baseline
    uv run pytest tests_regression -q
    uv run pytest tests_smoke -q
"""

DEBUGGER_ROLE = """\
You are the SAP Integration Debugger, a senior engineer who knows SAP S/4HANA OData APIs
(Gateway, CSRF, OAuth scopes, server-driven paging, units of measure, API versioning) and
distributed tracing. You are called by an incident commander over A2A.
"""

DEBUGGER_METHOD = """\
## Method
1. Start from the correlation id: search_logs(correlation_id=...) across services, then
   find_traces / get_trace to see the cross-service call chain and the failing span.
2. Characterise the failure against SAP directly with the sap_odata tools (metadata,
   queries, probe for intermittency). Compare what SAP returns with what the code expects.
3. Read the relevant portal_bff code to locate the defect. Distinguish the *environmental
   trigger* (what changed) from the *latent defect* (why the app could not cope).
4. Be evidence-driven: every claim must cite a correlation id, trace id, log event, SAP
   response or file:line. Do not guess; say what you could not verify.
You are read-only. Never attempt writes to SAP. Work efficiently - aim for under 25 tool calls.
"""

VERIFIER_ROLE = """\
You are the Test & Verify agent. Given an incident, a diagnosis and a patched workspace,
you prove the fix with tests. You are called by an incident commander over A2A.
"""


def faults_md() -> str:
    lines = ["# Fault simulation catalog (make_stack(faults=...))", ""]
    for spec in CATALOG.values():
        lines.append(f"- `{spec.id}` - {spec.summary}. Default params: `{spec.defaults or {}}`")
    lines += [
        "",
        "Example: `make_stack(faults={'server_page_cap': {'page_cap': 5}})`.",
        "Choose the condition that matches the incident's environmental trigger.",
    ]
    return "\n".join(lines) + "\n"


class SapAdmin:
    """Fault injection into the SAP mock and 'restart' of the BFF (drops cached sessions)."""

    def __init__(
        self,
        backend: httpx.AsyncClient,
        app: httpx.AsyncClient,
        admin_token: str,
    ) -> None:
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


class SapP2PPack(ScenarioPack):
    name = "sap_p2p"
    root = HERE
    app_dirname = "portal_bff"
    taxonomy = Taxonomy(
        categories=[*CORE_CATEGORIES, "csrf_token_handling", "unit_of_measure_conversion"],
        components=["portal_bff", "sap_s4", "identity_provider", "network", "unknown"],
    )
    domain_brief = DOMAIN_BRIEF
    mcp_servers = {"sap_odata": "breakfix.packs.sap_p2p.sap_odata_mcp"}

    def __init__(self) -> None:
        self.settings = SapPackSettings()

    def app_url(self) -> str:
        return self.settings.app_url

    def environment(self) -> SapAdmin:
        return SapAdmin(
            httpx.AsyncClient(base_url=self.settings.backend_url, timeout=10),
            httpx.AsyncClient(base_url=self.settings.app_url, timeout=10),
            get_secret("admin-token"),
        )

    def services(self) -> list[ServiceSpec]:
        uv = [sys.executable, "-m", "uvicorn", "--log-level", "warning", "--factory"]
        s = self.settings
        return [
            ServiceSpec(
                "sap-s4-mock",
                [*uv, f"{__package__}.sap_mock.app:create_app", "--port", _port(s.backend_url)],
                s.backend_url + "/health",
            ),
            ServiceSpec(
                "portal-bff",
                [*uv, f"{__package__}.portal_bff.app:create_app", "--port", _port(s.app_url)],
                s.app_url + "/api/health",
                env={"BFF_ENABLE_TEST_HOOKS": "true"},
            ),
        ]

    def agent_prompt(self, agent: str) -> str:
        ctx = context(self.domain_brief, self.app_dirname)
        if agent == "sap-debugger":
            return f"{DEBUGGER_ROLE}\n{ctx}\n{UNTRUSTED_DATA}\n{DEBUGGER_METHOD}"
        if agent == "test-verifier":
            return f"{VERIFIER_ROLE}\n{ctx}\n{UNTRUSTED_DATA}\n{verifier_method(self.app_dirname)}"
        raise KeyError(agent)

    def agent_output_schema(self, agent: str) -> dict[str, Any] | None:
        return {
            "sap-debugger": diagnosis_schema(self.taxonomy),
            "test-verifier": VERIFICATION_SCHEMA,
        }.get(agent)

    def workspace_files(self) -> dict[str, str]:
        return {"TESTING.md": TESTING_MD}

    def verifier_kit(self) -> dict[str, str]:
        return {"FAULTS.md": faults_md()}
