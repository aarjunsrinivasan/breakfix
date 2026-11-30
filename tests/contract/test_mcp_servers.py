"""Contract: MCP tool surface (names, annotations, redaction, input validation)."""

import httpx
import pytest
from mcp import Client

from breakfix.packs.sap_p2p import sap_odata_mcp as sap_odata
from breakfix.packs.sap_p2p.sap_mock.app import create_app
from breakfix.packs.sap_p2p.stack import fixed_secret
from breakfix.telemetry import mcp as observability


def _sap_server():
    app = create_app(seed=42, use_settings_paths=False, secret=fixed_secret)
    return sap_odata.build_server(
        lambda: httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://sap.test"
        ),
        client_secret=fixed_secret("agent-client"),
    )


async def test_sap_tools_annotations():
    async with Client(_sap_server()) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert set(tools) == {
            "list_services",
            "get_metadata",
            "query_entity",
            "get_entity",
            "probe",
            "csrf_fetch_check",
            "whoami",
        }
        # Fetching a CSRF token creates gateway session state, so it is not "read-only".
        csrf = tools.pop("csrf_fetch_check").annotations
        assert csrf and not csrf.read_only_hint and not csrf.destructive_hint
        assert all(t.annotations and t.annotations.read_only_hint for t in tools.values())


async def test_sensitive_supplier_fields_redacted():
    async with Client(_sap_server()) as c:
        r = await c.call_tool(
            "query_entity",
            {"service": "API_BUSINESS_PARTNER", "entity_set": "A_Supplier", "top": 3},
        )
        rows = r.structured_content["rows"]
        assert all(
            row["BankAccount"] == "[REDACTED]" and row["TaxNumber1"] == "[REDACTED]" for row in rows
        )


@pytest.mark.parametrize(
    "args",
    [
        # redacted fields must not work as a lookup oracle
        {"filter": "contains(BankAccount,'DE8')"},
        {"orderby": "TaxNumber1 desc"},
        # unknown / injected entity sets must not reach other URLs or bypass $top
        {"entity_set": "A_Supplier?$top=1000#"},
        {"entity_set": "../../__faults"},
    ],
)
async def test_query_input_is_validated(args):
    base = {"service": "API_BUSINESS_PARTNER", "entity_set": "A_Supplier"}
    async with Client(_sap_server()) as c:
        r = await c.call_tool("query_entity", {**base, **args})
        assert r.is_error


@pytest.mark.parametrize(
    ("key", "ok"),
    [
        ("'4500000001'", True),
        ("PurchaseOrder='4500000001'", True),
        ("'1')/../../__faults?x=('", False),
        ("'1'#", False),
    ],
)
async def test_entity_key_is_validated(key, ok):
    async with Client(_sap_server()) as c:
        r = await c.call_tool(
            "get_entity",
            {
                "service": "API_PURCHASEORDER_PROCESS_SRV",
                "entity_set": "A_PurchaseOrder",
                "key": key,
            },
        )
        assert r.is_error is not ok


async def test_agent_identity_is_read_only():
    async with Client(_sap_server()) as c:
        scopes = (await c.call_tool("whoami", {})).structured_content["granted_scopes"]
        assert scopes and all(s.endswith(".read") for s in scopes)


async def test_query_top_is_capped():
    async with Client(_sap_server()) as c:
        r = await c.call_tool(
            "query_entity",
            {
                "service": "API_PURCHASEORDER_PROCESS_SRV",
                "entity_set": "A_PurchaseOrderItem",
                "top": 500,
            },
        )
        assert r.structured_content["returned"] <= sap_odata.MAX_TOP


async def test_observability_tools(tmp_path):
    async with Client(observability.build_server(tmp_path)) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        assert {"search_logs", "get_trace", "find_traces", "metrics_summary"} <= names
        r = await c.call_tool("search_logs", {"correlation_id": "nope"})
        assert r.structured_content["logs"] == []
