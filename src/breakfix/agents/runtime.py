"""Shared Claude Agent SDK runtime: options factory + a run loop that emits audit events."""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AgentDefinition,
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    McpServerConfig,
    ResultMessage,
    TextBlock,
    ToolUseBlock,
)

from breakfix.core.config import get_settings

from .events import EventSink, summarize
from .hooks import AgentHooks, build_hooks
from .policy import AgentPolicy, PolicyContext

# Core stdio MCP servers available to every pack; packs add their own (pack.mcp_servers).
CORE_MCP_MODULES = {"observability": "breakfix.telemetry.mcp"}


def stdio_mcp_config(module: str) -> McpServerConfig:
    env = {
        k: v for k, v in os.environ.items() if k.startswith("BREAKFIX_") or k in ("PATH", "HOME")
    }
    env["BREAKFIX_VAR_DIR"] = str(get_settings().var_dir)  # absolute: the CLI's cwd differs
    env["BREAKFIX_LOG_STDOUT"] = "0"  # stdout is the MCP protocol channel
    return {"type": "stdio", "command": sys.executable, "args": ["-m", module], "env": env}


def _stderr(sink: EventSink, agent: str, line: str) -> None:
    sink.emit("cli_stderr", agent, line=line[:300])


@dataclass
class AgentRun:
    agent: str
    text: str
    structured: Any
    cost_usd: float
    turns: int
    tool_calls: int
    denied_calls: int
    duration_s: float
    is_error: bool
    session_id: str | None


# Environment for the `claude` CLI process behind every agent session (merged over os.environ).
CLI_ENV: dict[str, str] = {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}


def build_options(
    *,
    policy: AgentPolicy,
    system_prompt: str,
    workspace: Path,
    sink: EventSink,
    mcp_modules: dict[str, str] | None = None,
    extra_mcp: dict[str, McpServerConfig] | None = None,
    subagents: dict[str, tuple[AgentPolicy, AgentDefinition]] | None = None,
    output_schema: dict[str, Any] | None = None,
) -> tuple[ClaudeAgentOptions, AgentHooks]:
    settings = get_settings()
    modules = {**CORE_MCP_MODULES, **(mcp_modules or {})}
    mcp: dict[str, McpServerConfig] = {
        name: stdio_mcp_config(modules[name]) for name in policy.mcp_tools if name in modules
    }
    mcp.update(extra_mcp or {})

    contexts = {policy.name: PolicyContext(policy, workspace, workspace)}
    agents: dict[str, AgentDefinition] = {}
    tools = list(policy.builtin_tools)
    allowed = policy.allowed_tool_names()
    for name, (sub_policy, definition) in (subagents or {}).items():
        contexts[name] = PolicyContext(sub_policy, workspace, workspace)
        agents[name] = definition
        tools.extend(t for t in sub_policy.builtin_tools if t not in tools)
        # Union is safe: the PreToolUse guard enforces each agent's own policy.
        allowed.extend(t for t in sub_policy.allowed_tool_names() if t not in allowed)

    if output_schema:
        allowed.append("StructuredOutput")
    hooks = build_hooks(policy.name, contexts, sink)
    options = ClaudeAgentOptions(
        # Newer CLIs may move a long-running sub-agent (the code-fixer) to the background and
        # hand the parent an "async_launched" result. The parent then ends its turn, the SDK
        # session closes, and the fix never lands (observed: 5/100 instead of 100/100). An
        # incident run is one synchronous conversation, so background tasks are disabled.
        env={**CLI_ENV},
        model=settings.model,
        effort=settings.effort,  # type: ignore[arg-type]
        system_prompt=system_prompt,
        tools=tools,
        allowed_tools=allowed,
        mcp_servers=mcp,
        strict_mcp_config=True,
        permission_mode="dontAsk",
        hooks=hooks.matchers,  # type: ignore[arg-type]
        cwd=str(workspace),
        setting_sources=[],
        max_turns=settings.max_turns,
        max_budget_usd=settings.max_budget_usd,
        agents=agents or None,
        output_format=({"type": "json_schema", "schema": output_schema} if output_schema else None),
        stderr=lambda line: _stderr(sink, policy.name, line),
    )
    return options, hooks


async def run_agent(
    *,
    policy: AgentPolicy,
    system_prompt: str,
    prompt: str,
    workspace: Path,
    sink: EventSink,
    mcp_modules: dict[str, str] | None = None,
    extra_mcp: dict[str, McpServerConfig] | None = None,
    subagents: dict[str, tuple[AgentPolicy, AgentDefinition]] | None = None,
    output_schema: dict[str, Any] | None = None,
) -> AgentRun:
    options, hooks = build_options(
        policy=policy,
        system_prompt=system_prompt,
        workspace=workspace,
        sink=sink,
        mcp_modules=mcp_modules,
        extra_mcp=extra_mcp,
        subagents=subagents,
        output_schema=output_schema,
    )
    started = time.perf_counter()
    sink.emit("agent_started", policy.name, model=options.model, prompt=summarize(prompt, 800))
    texts: list[str] = []
    result: ResultMessage | None = None
    async with ClaudeSDKClient(options=options) as client:
        await client.query(prompt)
        async for message in client.receive_response():
            if isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, TextBlock) and block.text.strip():
                        texts.append(block.text)
                        sink.emit("assistant_text", policy.name, text=summarize(block.text, 1500))
                    elif isinstance(block, ToolUseBlock) and block.name in {"Agent", "Task"}:
                        sink.emit(
                            "subagent_invoked",
                            policy.name,
                            subagent=block.input.get("subagent_type"),
                            description=block.input.get("description"),
                        )
            elif isinstance(message, ResultMessage):
                result = message

    run = AgentRun(
        agent=policy.name,
        text=(result.result if result and result.result else "\n".join(texts[-1:])),
        structured=result.structured_output if result else None,
        cost_usd=float(result.total_cost_usd or 0) if result else 0.0,
        turns=result.num_turns if result else 0,
        tool_calls=hooks.counters["tool_calls"],
        denied_calls=hooks.counters["denied"],
        duration_s=round(time.perf_counter() - started, 1),
        is_error=bool(result.is_error) if result else True,
        session_id=result.session_id if result else None,
    )
    sink.emit(
        "agent_finished",
        policy.name,
        cost_usd=run.cost_usd,
        turns=run.turns,
        tool_calls=run.tool_calls,
        denied_calls=run.denied_calls,
        duration_s=run.duration_s,
        is_error=run.is_error,
        stop=getattr(result, "subtype", None),
    )
    return run
