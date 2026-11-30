# ADR 0001: MCP for tools, A2A for agents, sub-agents for tight loops

**Status:** accepted · 2026-11-30

## Context
The harness needs agents to reach three kinds of things:

1. deterministic capabilities: SAP OData reads, log and trace queries;
2. other autonomous agents that own a skill: diagnosis, verification;
3. a helper that edits code inside the orchestrator's own sandbox.

Each could be modelled as a "tool", but they differ in lifecycle, trust and ownership.

## Decision
| Kind | Mechanism | Why |
|---|---|---|
| Deterministic capability | **MCP server** (`sap_odata`, `observability`), stdio or streamable HTTP | Schema-described, stateless, reusable by any MCP client (Agent SDK, Claude Code via `.mcp.json`). Read-only annotations. Governed at the server: identity, redaction, page caps. |
| Autonomous peer agent | **A2A** (JSON-RPC over HTTP, Agent Card, task lifecycle, streaming status, artifacts) | Independently deployable and scalable. Owned by another team. Discoverable through its Agent Card. Authenticated as a service (OAuth2 bearer, JWKS). Long-running tasks with progress. |
| Helper inside the same sandbox and trust boundary | **Agent SDK sub-agent** (`AgentDefinition`) | No network hop. Shares the workspace. Still policy-checked per `agent_type`. |
| Orchestrator-only control-plane tools | **In-process SDK MCP server** (`create_sdk_mcp_server`) | Direct access to run state (`submit_rca` validates against the pydantic RCA schema) without exposing it over the network. |

## Consequences
- Specialist agents can be swapped or scaled without changing the Commander. Cards are
  fetched at run time through `list_remote_agents`.
- Structured results cross the A2A boundary as data artifacts: the agent's
  `output_format` JSON plus usage. Human-readable text travels alongside.
- More moving parts than a single process. `breakfix up` and the compose file absorb that for
  local work.
