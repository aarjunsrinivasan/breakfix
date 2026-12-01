"""Agent registry + tool-call policy. Pure (no SDK import), so it is fully unit-testable.

`evaluate()` is the single permission authority: the SDK runs in ``dontAsk`` mode and the
PreToolUse hook asks this module about every call. Anything not explicitly allowed is denied.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

FILE_READ_TOOLS = {"Read", "Grep", "Glob"}
FILE_WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SUBAGENT_TOOLS = {"Agent", "Task"}
# SDK-internal tools that carry no capability (e.g. structured output delivery).
FRAMEWORK_TOOLS = {"StructuredOutput"}
# Newlines and `$` matter: shlex treats "\n" as whitespace, but the shell runs a second
# command; `$VAR` / `${...}` expand to arbitrary text.
SHELL_META = re.compile(r"[;&|`<>\n\r$]")
SECRET_PATTERNS = (".env", "id_rsa", ".pem", "credentials", "secret")
# pytest options that load code or config from outside the sandbox.
PYTEST_DENY_LONG = {"--rootdir", "--confcutdir", "--override-ini", "--pyargs", "--basetemp"}
PYTEST_DENY_SHORT = set("pco")


class SkillSpec(BaseModel):
    id: str
    name: str
    description: str
    tags: list[str] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)


class AgentPolicy(BaseModel):
    name: str
    description: str
    transport: Literal["in-process", "subagent", "a2a"]
    port: int | None = None  # A2A agents only
    # Job in the incident workflow. The commander and the pipeline find agents by role,
    # never by their position in agents.yaml.
    role: Literal["diagnoser", "verifier"] | None = None
    builtin_tools: list[str] = Field(default_factory=list)
    mcp_tools: dict[str, list[str]] = Field(default_factory=dict)
    read_roots: list[str] = Field(default_factory=list)
    write_roots: list[str] = Field(default_factory=list)
    bash_allow: list[str] = Field(default_factory=list)
    subagents: list[str] = Field(default_factory=list)
    a2a: list[str] = Field(default_factory=list)
    skills: list[SkillSpec] = Field(default_factory=list)

    @property
    def url(self) -> str:
        """A2A base URL: ``BREAKFIX_AGENT_URL_<NAME>`` or ``http://127.0.0.1:<port>``."""
        env = "BREAKFIX_AGENT_URL_" + self.name.upper().replace("-", "_")
        return os.environ.get(env) or f"http://127.0.0.1:{self.port}"

    def allowed_tool_names(self) -> list[str]:
        """Names for ClaudeAgentOptions.allowed_tools (``mcp__<server>__<tool>`` form)."""
        names = list(self.builtin_tools)
        for server, tools in self.mcp_tools.items():
            if "*" in tools:
                names.append(f"mcp__{server}")
            else:
                names.extend(f"mcp__{server}__{t}" for t in tools)
        return names


def load_registry(path: Path, values: dict[str, str] | None = None) -> dict[str, AgentPolicy]:
    """Load an agents.yaml. ``{key}`` placeholders from ``values`` are substituted;
    ``{workspace}`` is left for PolicyContext (it differs per run)."""
    text = path.read_text()
    for key, value in (values or {}).items():
        text = text.replace("{" + key + "}", value)
    raw = yaml.safe_load(text)
    return {
        name: AgentPolicy.model_validate({"name": name, **spec})
        for name, spec in raw["agents"].items()
    }


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason: str = ""


@dataclass
class PolicyContext:
    """Binds a policy to concrete paths for one run."""

    policy: AgentPolicy
    workspace: Path
    cwd: Path
    extra: dict[str, Any] = field(default_factory=dict)

    def _roots(self, templates: list[str]) -> list[Path]:
        return [Path(t.format(workspace=self.workspace)).resolve() for t in templates]

    @property
    def read_roots(self) -> list[Path]:
        return self._roots(self.policy.read_roots + self.policy.write_roots)

    @property
    def write_roots(self) -> list[Path]:
        return self._roots(self.policy.write_roots)

    def resolve(self, raw: str) -> Path:
        p = Path(raw).expanduser()
        return (p if p.is_absolute() else self.cwd / p).resolve()


def _within(path: Path, roots: list[Path]) -> bool:
    return any(path == r or r in path.parents for r in roots)


def _path_arg(tool: str, tool_input: dict[str, Any]) -> str | None:
    if tool in {"Read", "Edit", "Write", "MultiEdit"}:
        return tool_input.get("file_path")
    if tool == "NotebookEdit":
        return tool_input.get("notebook_path")
    if tool in {"Grep", "Glob"}:
        return tool_input.get("path")
    return None


def _escaping_pattern(tool: str, tool_input: dict[str, Any]) -> str | None:
    """Glob ``pattern`` / Grep ``glob`` can point outside ``path`` (absolute, ``..``, ``~``)."""
    key = {"Glob": "pattern", "Grep": "glob"}.get(tool)
    pattern = str(tool_input.get(key) or "") if key else ""
    if pattern.startswith(("/", "~")) or ".." in Path(pattern).parts:
        return pattern
    return None


def _check_files(ctx: PolicyContext, tool: str, tool_input: dict[str, Any]) -> Decision:
    policy = ctx.policy
    if pattern := _escaping_pattern(tool, tool_input):
        return Decision(False, f"Search pattern may not leave the sandbox ({pattern})")
    raw = _path_arg(tool, tool_input)
    target = ctx.resolve(raw) if raw else ctx.cwd.resolve()
    if any(s in target.name.lower() for s in SECRET_PATTERNS):
        return Decision(False, f"Access to secret-like file '{target.name}' is blocked")
    if tool in FILE_WRITE_TOOLS:
        if not _within(target, ctx.write_roots):
            return Decision(False, f"{policy.name} may not modify {target}")
    elif not _within(target, ctx.read_roots):
        return Decision(False, f"{policy.name} may not read outside its sandbox ({target})")
    return Decision(True)


def _check_bash(ctx: PolicyContext, tool_input: dict[str, Any]) -> Decision:
    policy = ctx.policy
    command = str(tool_input.get("command", "")).strip()
    if SHELL_META.search(command):
        return Decision(False, "Shell chaining, pipes, redirection and expansion are not allowed")
    try:
        argv = shlex.split(command)
    except ValueError:
        return Decision(False, "Unparseable command")
    normalized = " ".join(argv)
    prefix = next(
        (p for p in policy.bash_allow if normalized == p or normalized.startswith(p + " ")), None
    )
    if prefix is None:
        return Decision(False, f"Command not in allowlist: {policy.bash_allow}")
    for arg in argv[len(prefix.split()) :]:
        if arg.startswith("--"):
            if arg.split("=", 1)[0] in PYTEST_DENY_LONG:
                return Decision(False, f"Option {arg} is not allowed")
        elif arg.startswith("-") and len(arg) > 1:
            if PYTEST_DENY_SHORT & set(arg[1:]):
                return Decision(False, f"Option {arg} is not allowed")
        elif not _within(ctx.resolve(arg.split("::", 1)[0]), ctx.read_roots):
            return Decision(False, f"Argument {arg!r} points outside the sandbox")
    return Decision(True)


def evaluate(ctx: PolicyContext, tool: str, tool_input: dict[str, Any]) -> Decision:
    policy = ctx.policy

    if tool.startswith("mcp__"):
        _, server, *rest = tool.split("__")
        name = "__".join(rest)
        allowed = policy.mcp_tools.get(server)
        if allowed is None:
            return Decision(False, f"{policy.name} has no access to MCP server '{server}'")
        if "*" not in allowed and name not in allowed:
            return Decision(False, f"{policy.name} may not call {server}.{name}")
        return Decision(True)

    if tool in FRAMEWORK_TOOLS:
        return Decision(True)
    if tool not in policy.builtin_tools:
        return Decision(False, f"Tool '{tool}' is not in {policy.name}'s allowlist")
    if tool in FILE_READ_TOOLS | FILE_WRITE_TOOLS:
        return _check_files(ctx, tool, tool_input)
    if tool == "Bash":
        return _check_bash(ctx, tool_input)
    if tool in SUBAGENT_TOOLS:
        # Sub-agent calls are attributed by agent_type and checked against their own policy.
        return Decision(True)
    return Decision(False, f"No policy rule for tool '{tool}' (fail closed)")
