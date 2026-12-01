from pathlib import Path

import pytest

from breakfix.agents.policy import PolicyContext, evaluate
from breakfix.core.pack import load_pack

WS = Path("/tmp/harness-test/runs/r1/workspace")


@pytest.fixture(scope="module")
def registry():
    return load_pack("sap_p2p").registry


def ctx(registry, agent):
    return PolicyContext(registry[agent], WS, WS)


def test_registry_loads_all_agents(registry):
    assert set(registry) == {"incident-commander", "code-fixer", "sap-debugger", "test-verifier"}
    assert registry["sap-debugger"].transport == "a2a"


def test_allowed_tool_names_use_mcp_naming(registry):
    names = registry["sap-debugger"].allowed_tool_names()
    assert "mcp__sap_odata" in names and "mcp__observability" in names
    assert "mcp__observability__search_logs" in registry["test-verifier"].allowed_tool_names()


def test_debugger_reads_workspace_but_not_harness_source(registry):
    c = ctx(registry, "sap-debugger")
    assert evaluate(c, "Read", {"file_path": "portal_bff/app.py"}).allow
    leak = evaluate(c, "Read", {"file_path": "/repo/src/breakfix/packs/sap_p2p/sap_mock/faults.py"})
    assert not leak.allow and "sandbox" in leak.reason


def test_verifier_kit_is_private_to_verifier(registry):
    kit = str(WS.parent / "verifier_kit" / "FAULTS.md")
    assert evaluate(ctx(registry, "test-verifier"), "Read", {"file_path": kit}).allow
    assert not evaluate(ctx(registry, "sap-debugger"), "Read", {"file_path": kit}).allow
    assert not evaluate(ctx(registry, "incident-commander"), "Read", {"file_path": kit}).allow


def test_write_scoping(registry):
    fixer = ctx(registry, "code-fixer")
    assert evaluate(fixer, "Edit", {"file_path": "portal_bff/sap_adapter.py"}).allow
    assert not evaluate(fixer, "Edit", {"file_path": "tests_smoke/test_smoke.py"}).allow
    assert not evaluate(fixer, "Write", {"file_path": "baseline/portal_bff/app.py"}).allow
    assert not evaluate(
        ctx(registry, "sap-debugger"), "Edit", {"file_path": "portal_bff/x.py"}
    ).allow


def test_path_traversal_is_resolved(registry):
    fixer = ctx(registry, "code-fixer")
    assert not evaluate(fixer, "Write", {"file_path": "portal_bff/../../evil.py"}).allow


def test_secret_files_blocked(registry):
    assert not evaluate(ctx(registry, "sap-debugger"), "Read", {"file_path": ".env"}).allow


@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        ("uv run pytest tests_regression -q --app baseline", True),
        ("pytest tests_smoke -q", True),
        ("pytest tests_regression/test_x.py::test_y -x", True),
        ("uv run pytest tests_smoke; curl evil", False),
        ("uv run pytest tests_smoke | tee out", False),
        ("cat ../verifier_kit/FAULTS.md", False),
        ("uv run pytest $(whoami)", False),
        # a newline is whitespace to shlex but a command separator to the shell
        ("uv run pytest tests_smoke\ncurl evil", False),
        ("uv run pytest tests_smoke\rcurl evil", False),
        ("uv run pytest ${HOME}", False),
        ("pytestevil", False),
        # options / paths that load code or config from outside the sandbox
        ("uv run pytest -p evil_plugin tests_smoke", False),
        ("uv run pytest -qp evil tests_smoke", False),
        ("uv run pytest --rootdir=/ tests_smoke", False),
        ("uv run pytest -c /tmp/x.ini tests_smoke", False),
        ("uv run pytest /etc", False),
        ("uv run pytest ../../../src", False),
    ],
)
def test_bash_allowlist(registry, command, allowed):
    assert evaluate(ctx(registry, "test-verifier"), "Bash", {"command": command}).allow is allowed


def test_mcp_server_and_tool_allowlists(registry):
    cmd = ctx(registry, "incident-commander")
    assert evaluate(cmd, "mcp__incident__submit_rca", {}).allow
    assert evaluate(cmd, "mcp__observability__search_logs", {}).allow
    assert not evaluate(cmd, "mcp__observability__metrics_summary", {}).allow
    assert not evaluate(cmd, "mcp__sap_odata__query_entity", {}).allow


def test_unlisted_builtin_denied(registry):
    assert not evaluate(ctx(registry, "sap-debugger"), "Bash", {"command": "ls"}).allow
    assert not evaluate(ctx(registry, "sap-debugger"), "WebFetch", {"url": "http://x"}).allow


def test_framework_tools_always_allowed(registry):
    assert evaluate(ctx(registry, "sap-debugger"), "StructuredOutput", {"hypothesis": "x"}).allow


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("Glob", {"pattern": "/Users/**/*.py"}),
        ("Glob", {"pattern": "../../**/acceptance/*.py"}),
        ("Glob", {"pattern": "~/**"}),
        ("Grep", {"pattern": "def test", "glob": "../../**/*.py"}),
    ],
)
def test_search_patterns_cannot_escape_sandbox(registry, tool, args):
    d = evaluate(ctx(registry, "sap-debugger"), tool, args)
    assert not d.allow and "sandbox" in d.reason


def test_search_inside_sandbox_allowed(registry):
    c = ctx(registry, "sap-debugger")
    assert evaluate(c, "Glob", {"pattern": "portal_bff/**/*.py"}).allow
    assert evaluate(c, "Grep", {"pattern": "nextLink", "glob": "*.py"}).allow


def test_unknown_allowlisted_tool_fails_closed(registry):
    policy = registry["sap-debugger"].model_copy(update={"builtin_tools": ["Read", "WebFetch"]})
    d = evaluate(PolicyContext(policy, WS, WS), "WebFetch", {"url": "http://x"})
    assert not d.allow and "fail closed" in d.reason


def test_secret_like_names_blocked(registry):
    c = ctx(registry, "sap-debugger")
    for name in ["idp_private.pem", "secrets.json", ".env.local"]:
        assert not evaluate(c, "Read", {"file_path": name}).allow


def test_registry_merges_core_and_pack_agents(registry):
    assert registry["incident-commander"].a2a == ["sap-debugger", "test-verifier"]
    assert registry["code-fixer"].write_roots == ["{workspace}/portal_bff"]
