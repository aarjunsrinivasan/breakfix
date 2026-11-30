"""Live end-to-end: real Claude agents against the running stack (`harness up`).

uv run pytest -m live tests/live -s
"""

import os

import pytest

from breakfix.core.runner import ScenarioRunner

pytestmark = pytest.mark.live


@pytest.mark.skipif(
    os.environ.get("BREAKFIX_LIVE") != "1", reason="set BREAKFIX_LIVE=1 with the stack up"
)
async def test_agents_resolve_pagination_incident():
    report = await ScenarioRunner().run("pagination_truncation", mode="live")
    assert report.status == "completed", report.error
    assert report.score and report.score.passed, report.score
