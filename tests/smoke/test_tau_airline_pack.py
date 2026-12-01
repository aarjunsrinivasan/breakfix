"""The airline pack (tau2-bench airline domain): benchmark validity, the full harness pipeline
in-process, and the read-only PSS MCP server. No sockets, no LLM."""

import httpx
import pytest
from mcp import Client

from breakfix.core.config import Settings
from breakfix.core.pack import load_pack
from breakfix.core.runner import ScenarioRunner
from breakfix.core.workspace import apply_patch, create_workspace, run_pytest, workspace_diff
from breakfix.packs.tau_airline import pss_mcp
from breakfix.packs.tau_airline.airline_gateway.app import create_app as create_gateway
from breakfix.packs.tau_airline.airline_gateway.config import GatewaySettings
from breakfix.packs.tau_airline.airline_gateway.pss_client import PssClient
from breakfix.packs.tau_airline.pack import AirlineAdmin
from breakfix.packs.tau_airline.pss_mock.app import create_app as create_pss
from breakfix.packs.tau_airline.stack import fixed_secret, make_stack

PACK = load_pack("tau_airline")


def _asgi(app, base_url):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url=base_url
    )


def test_pack_contract():
    assert set(PACK.scenarios) == {"fare_minor_units", "tier_codes", "utc_timestamps"}
    reg = PACK.registry
    assert {"incident-commander", "code-fixer", "airline-debugger", "test-verifier"} <= set(reg)
    assert reg["code-fixer"].write_roots == ["{workspace}/airline_gateway"]
    assert reg["incident-commander"].a2a == ["airline-debugger", "test-verifier"]


@pytest.mark.parametrize("scenario_id", list(PACK.scenarios))
def test_acceptance_discriminates(tmp_path, scenario_id):
    """Every hidden test file fails on the shipped gateway and passes with the reference fix."""
    sc = PACK.scenarios[scenario_id]
    baseline_ok, out = run_pytest([sc.acceptance_path], PACK.app_source, PACK.acceptance_dir)
    assert not baseline_ok, f"acceptance passes on buggy code:\n{out}"

    ws = create_workspace(tmp_path, PACK)
    apply_patch(ws, sc.reference_fix_path)
    assert workspace_diff(ws, PACK.app_dirname), "reference fix changed nothing"
    fixed_ok, out = run_pytest(
        [sc.acceptance_path, PACK.acceptance_dir / PACK.smoke_test],
        ws / PACK.app_dirname,
        PACK.acceptance_dir,
    )
    assert fixed_ok, f"reference fix does not pass acceptance + smoke:\n{out}"


@pytest.fixture
async def runner(tmp_path):
    settings = Settings(var_dir=tmp_path)
    pss = create_pss(
        telemetry_dir=settings.telemetry_dir, use_settings_paths=False, secret=fixed_secret
    )
    gw_settings = GatewaySettings(
        pss_base_url="http://pss.test",
        enable_test_hooks=True,
        client_secret=fixed_secret("gateway-client"),
        admin_token=fixed_secret("admin-token"),
    )
    gateway = create_gateway(
        pss_client=PssClient(gw_settings, http=_asgi(pss, "http://pss.test")),
        settings=gw_settings,
        telemetry_dir=settings.telemetry_dir,
    )
    gw_http = _asgi(gateway, "http://gateway.test")
    env = AirlineAdmin(_asgi(pss, "http://pss.test"), gw_http, fixed_secret("admin-token"))
    r = ScenarioRunner(settings, pack=PACK, app_http=gw_http, environment=env)
    yield r
    await r.aclose()


@pytest.mark.parametrize(("mode", "passed", "score"), [("scripted", True, 100), ("noop", False, 5)])
@pytest.mark.parametrize("scenario_id", list(PACK.scenarios))
async def test_pipeline(runner, scenario_id, mode, passed, score):
    report = await runner.run(scenario_id, mode=mode)
    assert report.status == "completed", report.error
    assert report.pack == "tau_airline"
    symptom = next(t for t in report.triggers if t.symptom)
    expected = next(s for s in PACK.scenarios[scenario_id].trigger if s.symptom)
    assert symptom.status == expected.expect_status
    assert report.score and report.score.passed is passed and report.score.total == score


async def test_upstream_writes_are_stored_canonically():
    """The gateway writes back what it read (UTC timestamps under the fault); the PSS
    normalises it, so the database stays comparable with tau2-bench."""
    async with make_stack(faults={"booking_timestamps_utc": {}}) as s:
        before = s.store.reservation("EHGLP3")["created_at"]
        r = await s.tool("cancel_reservation", reservation_id="EHGLP3")
        assert r.status_code == 200 and r.json()["result"]["created_at"].endswith("Z")
        assert s.store.reservation("EHGLP3")["created_at"] == before


# ------------------------------------------------------------------ PSS MCP server
def _pss_server():
    app = create_pss(use_settings_paths=False, secret=fixed_secret)
    return pss_mcp.build_server(
        lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://p.test"),
        client_secret=fixed_secret("agent-client"),
    )


async def test_pss_mcp_tools_are_read_only():
    async with Client(_pss_server()) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert set(tools) == {
            "api_meta",
            "get_user",
            "get_reservation",
            "get_flight",
            "search_flights",
            "whoami",
        }
        assert all(t.annotations and t.annotations.read_only_hint for t in tools.values())
        who = (await c.call_tool("whoami", {})).structured_content
        assert who["granted_scopes"] == ["pss.read"]


async def test_pss_mcp_redacts_personal_data():
    async with Client(_pss_server()) as c:
        user = (await c.call_tool("get_user", {"user_id": "chen_lee_6825"})).structured_content
        body = user["body"]
        assert body["email"] == body["address"] == body["dob"] == "[REDACTED]"
        assert body["membership"] == "gold"
        cards = [m for m in body["payment_methods"].values() if m["source"] == "credit_card"]
        assert cards and all(m["last_four"] == "[REDACTED]" for m in cards)


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("get_user", {"user_id": "../__faults"}),
        ("get_reservation", {"reservation_id": "X?admin=1"}),
        ("get_flight", {"flight_number": "HAT001", "date": "2024-05-20/../.."}),
        ("search_flights", {"origin": "jfk", "destination": "SFO", "date": "2024-05-20"}),
    ],
)
async def test_pss_mcp_validates_input(tool, args):
    async with Client(_pss_server()) as c:
        r = await c.call_tool(tool, args)
        assert r.is_error
