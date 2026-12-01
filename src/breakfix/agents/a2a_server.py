"""Expose a Claude Agent SDK agent as an A2A (Agent2Agent, JSON-RPC over HTTP) service.

* Agent Card at ``/.well-known/agent-card.json`` (public) advertising skills + bearer auth.
* JSON-RPC endpoint at ``/a2a`` protected by OAuth2 bearer JWT (audience ``a2a-agents``,
  scope ``a2a.invoke``) verified against the IdP's JWKS.
* Each A2A task runs one agent session; progress is streamed as task status updates and the
  result is returned as a text + structured data artifact.

Run: ``python -m breakfix.agents.a2a_server --agent <name>`` (port from agents.yaml)
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import uvicorn
from a2a.helpers import new_data_part, new_task_from_user_message, new_text_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import (
    add_a2a_routes_to_fastapi,
    create_agent_card_routes,
    create_jsonrpc_routes,
)
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentProvider,
    AgentSkill,
    HTTPAuthSecurityScheme,
    SecurityRequirement,
    SecurityScheme,
    StringList,
    TaskState,
)
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH, PROTOCOL_VERSION_CURRENT
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from google.protobuf.json_format import MessageToDict

from breakfix.core.config import get_settings
from breakfix.core.pack import ScenarioPack, load_pack
from breakfix.idp.auth import (
    A2A_AUDIENCE,
    A2A_SCOPE,
    JWKS_PATH,
    AuthError,
    JwksVerifier,
    bearer_from_header,
    token_scopes,
)
from breakfix.telemetry.logging import configure_logging, get_logger

from .events import EventSink
from .policy import AgentPolicy
from .runtime import AgentRun, run_agent

RPC_PATH = "/a2a"
log = get_logger()

# run_agent-compatible callable (tests inject a fake one).
AgentRunner = Callable[..., Awaitable[AgentRun]]


def build_agent_card(policy: AgentPolicy, base_url: str) -> AgentCard:
    return AgentCard(
        name=policy.name,
        description=policy.description,
        version="0.1.0",
        provider=AgentProvider(organization="breakfix", url=base_url),
        supported_interfaces=[
            AgentInterface(
                protocol_binding="JSONRPC",
                url=base_url + RPC_PATH,
                protocol_version=PROTOCOL_VERSION_CURRENT,
            )
        ],
        capabilities=AgentCapabilities(streaming=True),
        default_input_modes=["text/plain", "application/json"],
        default_output_modes=["text/plain", "application/json"],
        security_schemes={
            "bearer": SecurityScheme(
                http_auth_security_scheme=HTTPAuthSecurityScheme(
                    scheme="bearer",
                    bearer_format="JWT",
                    description=f"OAuth2 client-credentials token, aud={A2A_AUDIENCE}, "
                    f"scope={A2A_SCOPE}",
                )
            )
        },
        security_requirements=[SecurityRequirement(schemes={"bearer": StringList(list=[])})],
        skills=[
            AgentSkill(
                id=s.id, name=s.name, description=s.description, tags=s.tags, examples=s.examples
            )
            for s in policy.skills
        ],
    )


def _safe_workspace(raw: str | None) -> Path:
    """Only accept workspaces inside the harness runs directory (no path injection)."""
    runs = get_settings().runs_dir.resolve()
    if not raw:
        raise ValueError("metadata.workspace is required")
    path = Path(raw).resolve()
    if runs not in path.parents or not path.is_dir():
        raise ValueError(f"workspace {raw!r} is not a harness run workspace")
    return path


class ClaudeAgentExecutor(AgentExecutor):
    def __init__(
        self, policy: AgentPolicy, pack: ScenarioPack, runner: AgentRunner = run_agent
    ) -> None:
        self.policy = policy
        self.pack = pack
        self.system_prompt = pack.agent_prompt(policy.name)
        self.output_schema = pack.agent_output_schema(policy.name)
        self.runner = runner
        self._pending: set[asyncio.Task[Any]] = set()  # keep progress updates alive until sent

    async def execute(self, context: RequestContext, event_queue: Any) -> None:
        assert context.message is not None
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        await updater.start_work()

        meta = MessageToDict(context.message.metadata) if context.message.metadata else {}
        try:
            workspace = _safe_workspace(meta.get("workspace"))
        except ValueError as exc:
            await updater.reject(new_text_message(str(exc), task_id=task.id))
            return
        run_id = str(meta.get("run_id", task.id))
        sink = EventSink(run_id, workspace.parent / "events.jsonl")

        loop = asyncio.get_running_loop()
        last_update = 0.0

        def forward(event: dict[str, Any]) -> None:
            nonlocal last_update
            # stream coarse progress over A2A (rate-limited), full detail goes to the sink file
            if event["kind"] in {"tool_call", "assistant_text"} and loop.time() - last_update > 2:
                last_update = loop.time()
                text = (
                    f"{event.get('tool')}"
                    if event["kind"] == "tool_call"
                    else event.get("text", "")
                )
                task = asyncio.ensure_future(
                    updater.update_status(
                        TaskState.TASK_STATE_WORKING,
                        message=new_text_message(f"[{self.policy.name}] {text}"[:300]),
                    )
                )
                self._pending.add(task)
                task.add_done_callback(self._pending.discard)

        sink.subscribe(forward)
        sink.emit("a2a_task_received", self.policy.name, task_id=task.id)
        try:
            run = await self.runner(
                policy=self.policy,
                system_prompt=self.system_prompt,
                prompt=context.get_user_input(),
                workspace=workspace,
                sink=sink,
                mcp_modules=self.pack.mcp_servers,
                output_schema=self.output_schema,
            )
        except Exception as exc:  # noqa: BLE001 - report agent failures as failed tasks
            log.exception("agent_run_failed", agent=self.policy.name)
            sink.emit("agent_error", self.policy.name, error=str(exc))
            await updater.failed(new_text_message(f"Agent failed: {exc}", task_id=task.id))
            return

        usage = {
            "cost_usd": run.cost_usd,
            "turns": run.turns,
            "tool_calls": run.tool_calls,
            "denied_calls": run.denied_calls,
            "duration_s": run.duration_s,
        }
        parts = [new_text_part(run.text or "(no text output)")]
        parts.append(new_data_part({"result": run.structured, "usage": usage}))
        await updater.add_artifact(parts, name=f"{self.policy.name}-result")
        if run.is_error:
            await updater.failed(new_text_message("Agent finished with an error", task_id=task.id))
        else:
            await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: Any) -> None:
        raise NotImplementedError("cancellation not supported")


def create_agent_app(
    agent_name: str,
    *,
    base_url: str | None = None,
    verifier: Any | None = None,
    runner: AgentRunner = run_agent,
    pack: ScenarioPack | None = None,
) -> FastAPI:
    settings = get_settings()
    pack = pack or load_pack()
    policy = pack.registry[agent_name]
    if policy.transport != "a2a":
        raise ValueError(f"{agent_name} is not an A2A agent")
    base_url = base_url or policy.url
    configure_logging(f"agent-{agent_name}", settings.telemetry_dir)

    card = build_agent_card(policy, base_url)
    handler = DefaultRequestHandler(
        agent_executor=ClaudeAgentExecutor(policy, pack, runner),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )
    app = FastAPI(title=f"A2A agent: {agent_name}")
    add_a2a_routes_to_fastapi(
        app,
        agent_card_routes=create_agent_card_routes(card),
        jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url=RPC_PATH),
    )
    jwks = verifier or JwksVerifier(settings.idp_url + JWKS_PATH, A2A_AUDIENCE)

    @app.middleware("http")
    async def require_bearer(request: Request, call_next: Any) -> Response:
        if request.url.path in {AGENT_CARD_WELL_KNOWN_PATH, "/health"}:
            return await call_next(request)
        try:
            claims = jwks.verify(bearer_from_header(request.headers.get("authorization")))
            if A2A_SCOPE not in token_scopes(claims):
                raise AuthError(403, "insufficient_scope", f"Scope {A2A_SCOPE} required")
        except AuthError as exc:
            log.warning("a2a_auth_failed", reason=exc.message, path=request.url.path)
            return JSONResponse(
                {"error": exc.code, "message": exc.message},
                status_code=exc.status,
                headers={"WWW-Authenticate": f'Bearer error="{exc.code}"'},
            )
        request.state.caller = claims.get("sub")
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "agent": agent_name}

    return app


def main() -> None:
    registry = load_pack().registry
    a2a_agents = sorted(n for n, p in registry.items() if p.transport == "a2a")
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent", required=True, choices=a2a_agents)
    parser.add_argument("--port", type=int, help="default: the agent's port in agents.yaml")
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    port = args.port or registry[args.agent].port
    if port is None:
        parser.error(f"no port for {args.agent}: pass --port or set it in agents.yaml")
    # With --port, the Agent Card must advertise that port: clients send tasks to the URL
    # in the card, so a stale card silently routes work to whatever agent owns the old port.
    app = create_agent_app(args.agent, base_url=f"http://{args.host}:{port}" if args.port else None)
    uvicorn.run(app, host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
