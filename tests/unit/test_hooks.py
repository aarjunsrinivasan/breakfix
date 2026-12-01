from pathlib import Path

from breakfix.agents.events import EventSink
from breakfix.agents.hooks import build_hooks
from breakfix.agents.policy import PolicyContext
from breakfix.core.pack import load_pack

WS = Path("/tmp/harness-test/runs/r1/workspace")


def _hooks():
    reg = load_pack("sap_p2p").registry
    contexts = {
        "incident-commander": PolicyContext(reg["incident-commander"], WS, WS),
        "code-fixer": PolicyContext(reg["code-fixer"], WS, WS),
    }
    sink = EventSink("r1")
    return build_hooks("incident-commander", contexts, sink), sink


async def test_guard_denies_commander_edit_but_allows_subagent_edit():
    hooks, sink = _hooks()
    guard = hooks.matchers["PreToolUse"][0].hooks[0]
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "portal_bff/app.py"}}
    denied = await guard(edit, "t1", None)
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    allowed = await guard({**edit, "agent_type": "code-fixer"}, "t2", None)
    assert allowed["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert hooks.counters == {"tool_calls": 2, "denied": 1}
    assert [e["decision"] for e in sink.events] == ["deny", "allow"]


async def test_unknown_subagent_is_denied():
    hooks, _ = _hooks()
    guard = hooks.matchers["PreToolUse"][0].hooks[0]
    out = await guard({"tool_name": "Read", "tool_input": {}, "agent_type": "rogue"}, "t", None)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


async def test_post_hook_audits_result():
    hooks, sink = _hooks()
    post = hooks.matchers["PostToolUse"][0].hooks[0]
    await post({"tool_name": "Read", "tool_response": {"ok": True}, "duration_ms": 3}, "t", None)
    assert sink.events[-1]["kind"] == "tool_result" and sink.events[-1]["duration_ms"] == 3
