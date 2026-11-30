# ADR 0002: Agent least privilege, enforced in layers

**Status:** accepted · 2026-11-30

## Context
Agents debug systems of record (SAP) and edit code. A prompt-injected or confused agent must
not be able to:
- post business documents;
- read secrets or personal data;
- escape its sandbox;
- read the grading answer key.

## Decision
We enforce least privilege in layers, so that no single control is load-bearing:

1. **Identity.** Agents authenticate to SAP as `debug-agent`. The IdP grants only
   `requested ∩ allowed`, and the allowed set is `*.read`. Writes fail at SAP with 403,
   whatever the prompt says.
2. **Source-side data minimisation.** `sap_odata` redacts `BankAccount`, `TaxNumber1` and
   `EmailAddress` before returning rows. Hooks are not the place for this, because the data
   has already reached the agent's process by then.
3. **A single permission authority.** The SDK runs with `permission_mode="dontAsk"`, and the
   PreToolUse guard (`agents/hooks.py`, `agents/policy.py`) allows or denies every call
   against `agents.yaml`:
   - MCP server and tool allowlists;
   - read and write roots, resolved to absolute paths, which defeats `../` traversal;
   - a block on secret-like files;
   - a shell allowlist by command prefix that rejects `; & | ` > <` and `$(`.
   Sub-agent calls are attributed by `agent_type` and checked against the sub-agent's own
   policy.
4. **Sandbox.** Each run's `workspace/` is a copy. The hidden acceptance tests, the fault
   registry and the harness source live outside every agent's read roots. The fault
   catalog (`verifier_kit/`) is readable only by the verifier.
5. **Service authentication.** A2A requires a bearer JWT with `aud=a2a-agents` and
   `scope=a2a.invoke`, verified against the IdP JWKS. The workspace path in the task
   metadata must resolve inside the runs directory.
6. **Budget.** Each session is bounded by `max_turns` and `max_budget_usd`.

## Consequences
- In the first live run the guard blocked three attempted sandbox escapes. In each case an
  agent grepped the repo root, where the hidden tests live.
- **Residual risk:** the verifier can run `pytest` on tests it wrote, which means it executes
  arbitrary Python. Production hardening would run the verifier in a container or microVM
  with no network and a read-only bind mount, for example the Agent SDK `sandbox` settings,
  gVisor or Firecracker.
