"""Incident Commander: orchestrates diagnosis (A2A), fix (sub-agent) and verification (A2A).

In-process SDK MCP server ``incident`` exposes:
  get_incident, list_remote_agents, delegate_to_agent, submit_rca
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_agent_sdk import AgentDefinition, create_sdk_mcp_server, tool
from pydantic import ValidationError

from breakfix.core.models import RCA, rca_json_schema

from .a2a_client import RemoteAgents
from .events import EventSink, summarize
from .prompts import code_fixer_prompt, commander_prompt, context
from .runtime import AgentRun, run_agent

if TYPE_CHECKING:
    from breakfix.core.pack import ScenarioPack


@dataclass
class Incident:
    run_id: str
    title: str
    severity: str
    report: str
    correlation_id: str
    workspace: Path

    def ticket(self) -> dict[str, Any]:
        return {
            "incident_id": self.run_id,
            "title": self.title,
            "severity": self.severity,
            "user_report": self.report,
            "correlation_id": self.correlation_id,
            "workspace": str(self.workspace),
        }


@dataclass
class CommanderResult:
    rca: RCA | None
    run: AgentRun | None
    delegations: list[dict[str, Any]] = field(default_factory=list)


def _text(payload: Any, *, error: bool = False) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, indent=1, default=str)
    out: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if error:
        out["is_error"] = True
    return out


def incident_tools(
    incident: Incident, state: CommanderResult, pack: ScenarioPack, sink: EventSink, owner: str
) -> tuple[Any, Any]:
    """``get_incident`` and ``submit_rca``: shared by the commander and the solo agent."""

    @tool("get_incident", "Get the incident ticket being worked on.", {})
    async def get_incident(args: dict[str, Any]) -> dict[str, Any]:
        return _text(incident.ticket())

    taxonomy = pack.taxonomy

    @tool(
        "submit_rca",
        "Submit the final root-cause analysis. Call exactly once, at the end.",
        rca_json_schema(taxonomy),
    )
    async def submit_rca(args: dict[str, Any]) -> dict[str, Any]:
        try:
            rca = RCA.model_validate(args)
        except ValidationError as exc:
            return _text(f"Invalid RCA, fix and resubmit: {exc}", error=True)
        if errors := taxonomy.check(rca.category, rca.component):
            return _text(f"Invalid RCA, fix and resubmit: {'; '.join(errors)}", error=True)
        state.rca = rca
        sink.emit("rca_submitted", owner, rca=rca.model_dump(mode="json"))
        return _text("RCA recorded. You are done.")

    return get_incident, submit_rca


class IncidentCommander:
    def __init__(
        self, pack: ScenarioPack, sink: EventSink, remote: RemoteAgents | None = None
    ) -> None:
        self.pack = pack
        self.sink = sink
        registry = pack.registry
        self.policy = registry["incident-commander"]
        self.fixer_policy = registry["code-fixer"]
        self.remote = remote or RemoteAgents(
            {n: registry[n].url for n in self.policy.a2a if n in registry}
        )

    def _build_incident_server(self, incident: Incident, state: CommanderResult) -> Any:
        sink, remote = self.sink, self.remote

        @tool("list_remote_agents", "List remote A2A agents (from their Agent Cards).", {})
        async def list_remote_agents(args: dict[str, Any]) -> dict[str, Any]:
            return _text(await remote.cards())

        @tool(
            "delegate_to_agent",
            f"Delegate a task to a remote A2A agent ({', '.join(sorted(remote.urls))}) and "
            "wait for its result. Include all context the agent needs in `request`.",
            {
                "type": "object",
                "properties": {
                    "agent": {"type": "string", "enum": sorted(remote.urls)},
                    "request": {"type": "string"},
                },
                "required": ["agent", "request"],
            },
        )
        async def delegate_to_agent(args: dict[str, Any]) -> dict[str, Any]:
            agent, request = args["agent"], args["request"]
            sink.emit(
                "a2a_delegate", "incident-commander", to=agent, request=summarize(request, 800)
            )

            def on_update(text: str) -> None:
                sink.emit("a2a_update", agent, text=text)

            try:
                res = await remote.delegate(
                    agent,
                    request,
                    {"run_id": incident.run_id, "workspace": str(incident.workspace)},
                    on_update=on_update,
                )
            except Exception as exc:  # noqa: BLE001 - surface to the model, don't crash
                sink.emit("a2a_error", "incident-commander", to=agent, error=str(exc))
                return _text(f"Delegation to {agent} failed: {exc}", error=True)
            record = {"agent": agent, "state": res.state, "data": res.data}
            state.delegations.append(record)
            sink.emit(
                "a2a_result",
                agent,
                state=res.state,
                text=summarize(res.text, 1500),
                data=summarize(res.data, 1500),
            )
            return _text(
                {
                    "agent": agent,
                    "state": res.state,
                    "result": res.data.get("result"),
                    "summary": res.text,
                }
            )

        get_incident, submit_rca = incident_tools(
            incident, state, self.pack, sink, "incident-commander"
        )
        return create_sdk_mcp_server(
            "incident", "1.0.0", [get_incident, list_remote_agents, delegate_to_agent, submit_rca]
        )

    async def run(self, incident: Incident) -> CommanderResult:
        state = CommanderResult(rca=None, run=None)
        app_dir = self.pack.app_dirname
        fixer = AgentDefinition(
            description=f"Implements a minimal, production-quality fix in ./{app_dir}.",
            prompt=code_fixer_prompt(app_dir),
            tools=list(self.fixer_policy.builtin_tools),
        )
        team = {n: self.pack.registry[n].description for n in self.policy.a2a}
        system_prompt = commander_prompt(
            context(self.pack.domain_brief, app_dir),
            team,
            app_dir,
            diagnoser=self.pack.agent_for_role("diagnoser") or "",
            verifier=self.pack.agent_for_role("verifier"),
        )
        prompt = (
            f"New incident {incident.run_id} ({incident.severity}): {incident.title}\n\n"
            f"User report:\n{incident.report}\n\nWork it to resolution and submit the RCA."
        )
        state.run = await run_agent(
            policy=self.policy,
            system_prompt=system_prompt,
            prompt=prompt,
            workspace=incident.workspace,
            sink=self.sink,
            mcp_modules=self.pack.mcp_servers,
            extra_mcp={"incident": self._build_incident_server(incident, state)},
            subagents={"code-fixer": (self.fixer_policy, fixer)},
        )
        return state
