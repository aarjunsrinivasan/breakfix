"""Claude Agent SDK hooks: policy guard (PreToolUse) + audit trail (Pre/PostToolUse).

The guard is the single permission authority for a run: the SDK runs in ``dontAsk`` mode
and every call is explicitly allowed or denied here according to ``agents.yaml``.
Sub-agent calls are attributed via ``agent_type`` and checked against *their* policy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

from claude_agent_sdk import HookCallback, HookContext, HookMatcher

from .events import EventSink, summarize
from .policy import PolicyContext, evaluate


@dataclass
class AgentHooks:
    matchers: dict[str, list[HookMatcher]]
    counters: dict[str, int] = field(default_factory=lambda: {"tool_calls": 0, "denied": 0})


def build_hooks(main_agent: str, contexts: dict[str, PolicyContext], sink: EventSink) -> AgentHooks:
    counters = {"tool_calls": 0, "denied": 0}

    def _agent(input_data: dict[str, Any]) -> str:
        return str(input_data.get("agent_type") or main_agent)

    async def guard(
        input_data: Any, tool_use_id: str | None, context: HookContext
    ) -> dict[str, Any]:
        agent = _agent(input_data)
        tool = str(input_data.get("tool_name", ""))
        tool_input = dict(input_data.get("tool_input") or {})
        ctx = contexts.get(agent)
        if ctx is None:
            allow, reason = False, f"Unknown agent '{agent}' has no policy"
        else:
            decision = evaluate(ctx, tool, tool_input)
            allow, reason = decision.allow, decision.reason
        counters["tool_calls"] += 1
        sink.emit(
            "tool_call",
            agent,
            tool=tool,
            tool_use_id=tool_use_id,
            input=summarize(tool_input, 600),
            decision="allow" if allow else "deny",
            reason=reason,
        )
        if allow:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                }
            }
        counters["denied"] += 1
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": f"Blocked by policy: {reason}",
            }
        }

    async def audit_result(
        input_data: Any, tool_use_id: str | None, context: HookContext
    ) -> dict[str, Any]:
        sink.emit(
            "tool_result",
            _agent(input_data),
            tool=input_data.get("tool_name"),
            tool_use_id=tool_use_id,
            duration_ms=input_data.get("duration_ms"),
            output=summarize(input_data.get("tool_response"), 800),
        )
        return {}

    async def audit_failure(
        input_data: Any, tool_use_id: str | None, context: HookContext
    ) -> dict[str, Any]:
        sink.emit(
            "tool_error",
            _agent(input_data),
            tool=input_data.get("tool_name"),
            tool_use_id=tool_use_id,
            error=summarize(input_data.get("error"), 600),
        )
        return {}

    matchers: dict[str, list[HookMatcher]] = {
        "PreToolUse": [HookMatcher(matcher=None, hooks=[cast(HookCallback, guard)])],
        "PostToolUse": [HookMatcher(matcher=None, hooks=[cast(HookCallback, audit_result)])],
        "PostToolUseFailure": [
            HookMatcher(matcher=None, hooks=[cast(HookCallback, audit_failure)])
        ],
    }
    return AgentHooks(matchers=matchers, counters=counters)
