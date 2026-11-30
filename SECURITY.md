# Security

breakfix runs AI agents that read code, call tools and **execute tests they wrote**. It is
built for a developer machine or an isolated container, not for multi-tenant hosting.

## What is enforced

| Layer | Control |
|---|---|
| Tool policy | Every tool call goes through `agents/policy.py` (PreToolUse hook, SDK in `dontAsk` mode). Anything not explicitly allowed is denied. |
| Files | Reads and writes are confined to per-agent roots inside the run workspace, resolved against `..` and symlinks. Glob/Grep patterns cannot point outside. Secret-like file names are blocked. |
| Shell | Only allow-listed command prefixes. No `; & \| < > $ \` ` or newlines. pytest options that load outside code or config (`-p`, `-c`, `--rootdir`, ...) and path arguments outside the sandbox are refused. |
| Backend identity | Agents get a read-only OAuth client. The pack's MCP server redacts sensitive fields, refuses filters on them, and validates every service, entity and key argument. |
| Agent-to-agent | A2A calls need a JWT (`aud=a2a-agents`, `scope=a2a.invoke`) verified against the IdP's JWKS. Task workspaces must be inside `var/runs`. |
| Secrets | Nothing is hardcoded. Client secrets, admin tokens and the signing key are generated per install under `var/` (mode 0600), or come from `BREAKFIX_SECRET_*` env vars. |
| Grading | Hidden tests run in a subprocess with a minimal environment: no `ANTHROPIC_API_KEY`, no `BREAKFIX_SECRET_*`. |
| Harness API | Binds to 127.0.0.1. Live runs from non-loopback clients need `BREAKFIX_API_TOKEN`. CORS is off unless `BREAKFIX_CORS_ORIGINS` is set. |
| Audit | Every allow/deny decision is written to `var/runs/<id>/events.jsonl`. |

## What is *not* enforced (residual risk)

- **The policy hook is not an OS sandbox.** The test-verifier writes Python tests and runs
  them with pytest. That is arbitrary code execution as the user running the agents, with
  their file system and network access. The Claude CLI also passes its environment to the
  Bash tool. **Run live agents in `docker compose`**, which has no host mounts or host
  credentials, or in a throwaway VM.
- Agent-patched code is imported by the hidden tests. A malicious "fix" could tamper with
  grading in that subprocess. Scores measure capability, not adversarial robustness.
- Telemetry (logs, traces) is fed to models. Prompts mark it as untrusted data, but prompt
  injection through logged request fields cannot be ruled out.
- The mock IdP and backends are test doubles. Do not point the agents' tools at real
  production systems without a proper review of scopes and redaction.

## Deploying

The public demo is a static replay (GitHub Pages), with no backend and no keys. If you
host the live stack anyway, put it behind authentication, set `BREAKFIX_API_TOKEN` and keep
`BREAKFIX_MAX_BUDGET_USD` low.

## Reporting a vulnerability

Please open a private security advisory on GitHub (Security tab → "Report a
vulnerability") rather than a public issue.
