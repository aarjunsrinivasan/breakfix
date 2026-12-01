"""Contract: A2A agent surface (Agent Card, bearer auth, task lifecycle, artifacts)."""

import asyncio

import httpx
import pytest

from breakfix.agents.a2a_client import RemoteAgents
from breakfix.agents.a2a_server import create_agent_app
from breakfix.agents.runtime import AgentRun
from breakfix.core.config import get_settings
from breakfix.core.pack import load_pack
from breakfix.idp.auth import AuthError

BASE = "http://agent.test"


class StubVerifier:
    def verify(self, token):
        if token == "good":
            return {"sub": "incident-commander", "scope": "a2a.invoke"}
        if token == "noscope":
            return {"sub": "x", "scope": ""}
        raise AuthError(401, "invalid_token", "bad token")


class StubTokens:
    async def token(self):
        return "good"


async def stub_runner(*, policy, prompt, sink, **_):
    sink.emit("tool_call", policy.name, tool="mcp__observability__search_logs")
    await asyncio.sleep(0)
    return AgentRun(
        policy.name, f"ok: {prompt}", {"category": "pagination"}, 0.5, 4, 6, 1, 2.0, False, "s"
    )


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("BREAKFIX_VAR_DIR", str(tmp_path))
    get_settings.cache_clear()
    ws = tmp_path / "runs" / "r1" / "workspace"
    ws.mkdir(parents=True)
    yield ws
    get_settings.cache_clear()


@pytest.fixture
def remote(workspace):
    app = create_agent_app(
        "sap-debugger",
        base_url=BASE,
        verifier=StubVerifier(),
        runner=stub_runner,
        pack=load_pack("sap_p2p"),
    )

    def factory(headers):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), headers=headers, base_url=BASE
        )

    return app, RemoteAgents(urls={"sap-debugger": BASE}, tokens=StubTokens(), http_factory=factory)


async def test_agent_card_is_public_and_spec_compliant(remote):
    app, _ = remote
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as h:
        card = (await h.get("/.well-known/agent-card.json")).json()
    assert card["name"] == "sap-debugger"
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"
    assert "bearer" in card["securitySchemes"]
    assert {s["id"] for s in card["skills"]} == {
        "diagnose_integration_failure",
        "reconcile_document_flow",
    }


@pytest.mark.parametrize(("token", "status"), [(None, 401), ("bad", 401), ("noscope", 403)])
async def test_rpc_requires_scoped_bearer(remote, token, status):
    app, _ = remote
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as h:
        r = await h.post(
            "/a2a", json={"jsonrpc": "2.0", "id": 1, "method": "SendMessage"}, headers=headers
        )
    assert r.status_code == status


async def test_delegation_round_trip(remote, workspace):
    _, client = remote
    res = await client.delegate(
        "sap-debugger", "diagnose", {"run_id": "r1", "workspace": str(workspace)}
    )
    assert res.state == "TASK_STATE_COMPLETED"
    assert res.text == "ok: diagnose"
    assert res.data["result"] == {"category": "pagination"}
    assert res.data["usage"]["tool_calls"] == 6
    assert (workspace.parent / "events.jsonl").exists()


async def test_workspace_outside_runs_dir_is_rejected(remote):
    _, client = remote
    res = await client.delegate("sap-debugger", "x", {"run_id": "r1", "workspace": "/etc"})
    assert res.state == "TASK_STATE_REJECTED"
