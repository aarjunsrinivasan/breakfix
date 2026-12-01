"""The SDK options every agent session is started with."""

from breakfix.agents.events import EventSink
from breakfix.agents.runtime import build_options
from breakfix.core.pack import load_pack


def test_sub_agents_run_synchronously(tmp_path):
    """A backgrounded code-fixer lets the commander end its turn before the fix lands, so the
    CLI must not move sub-agents (or anything else) to the background."""
    policy = load_pack("sap_p2p").registry["incident-commander"]
    sink = EventSink("r1", tmp_path / "events.jsonl")
    options, _ = build_options(policy=policy, system_prompt="x", workspace=tmp_path, sink=sink)
    assert options.env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] == "1"
    assert options.permission_mode == "dontAsk" and options.setting_sources == []
