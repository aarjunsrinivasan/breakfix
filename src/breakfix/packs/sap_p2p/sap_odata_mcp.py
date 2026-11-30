"""SAP OData MCP server - a governed, read-only gateway from agents into S/4HANA.

Security posture (see docs/adr/0002-agent-least-privilege.md):
  * authenticates with the ``debug-agent`` OAuth client, which the IdP only grants
    ``*.read`` scopes - agents cannot post documents even if prompted to;
  * sensitive supplier fields (bank account, tax id, e-mail) are redacted at the source,
    before anything reaches a model (data minimisation);
  * redacted fields cannot be used in $filter / $orderby either (no lookup oracle);
  * service, entity set and key arguments are validated against the API catalogue, so a
    tool call cannot be steered to other URLs or bypass the page-size cap;
  * page sizes are capped to protect both the backend and the agent's context window.

Run (stdio):            python -m breakfix.packs.sap_p2p.sap_odata_mcp
Run (streamable HTTP):  python -m breakfix.packs.sap_p2p.sap_odata_mcp --http --port 8402
"""

from __future__ import annotations

import argparse
import re
import time
from collections.abc import Callable
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from breakfix.core.secrets import get_secret

from .pack import SapPackSettings
from .sap_api import AGENT_CLIENT_ID, ODATA_ROOT, SERVICES

MAX_TOP = 50
SENSITIVE_FIELDS = frozenset({"BankAccount", "TaxNumber1", "EmailAddress"})
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
# Fetching a CSRF token creates server-side session state (no business data is written).
SESSION_STATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
# 'value'  or  Field='value',Field2='value'  (no characters that could alter the URL)
_VALUE = r"'(?:[^'/?#()]|'')*'"
KEY_PATTERN = re.compile(rf"^(?:{_VALUE}|\w+={_VALUE}(?:,\w+={_VALUE})*)$")


class ToolInputError(ValueError):
    pass


def _check_target(service: str, entity_set: str | None = None) -> None:
    if service not in SERVICES:
        raise ToolInputError(f"Unknown service {service!r}. Use list_services.")
    if entity_set is not None and entity_set not in SERVICES[service]:
        raise ToolInputError(f"Unknown entity set {entity_set!r} in {service}.")


def _check_no_sensitive(**options: str | None) -> None:
    for name, value in options.items():
        used = {f for f in SENSITIVE_FIELDS if value and re.search(rf"\b{f}\b", value)}
        if used:
            raise ToolInputError(f"Redacted fields cannot be used in {name}: {sorted(used)}")


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if k in SENSITIVE_FIELDS else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


class SapReader:
    """Thin authenticated OData reader used by the MCP tools."""

    def __init__(self, http: httpx.AsyncClient, client_id: str, client_secret: str) -> None:
        self.http = http
        self.client_id = client_id
        self.client_secret = client_secret
        self._token: str | None = None
        self._expiry = 0.0
        self.granted_scopes = ""

    async def token(self) -> str:
        if self._token and time.time() < self._expiry - 30:
            return self._token
        resp = await self.http.post(
            "/oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
        )
        resp.raise_for_status()
        body = resp.json()
        self._token, self.granted_scopes = body["access_token"], body.get("scope", "")
        self._expiry = time.time() + float(body.get("expires_in", 300))
        return self._token

    async def get(
        self, path: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        auth = {"Authorization": f"Bearer {await self.token()}", **(headers or {})}
        return await self.http.get(path, params=params, headers=auth)


def _result(resp: httpx.Response, elapsed_ms: float) -> dict[str, Any]:
    try:
        body: Any = resp.json()
    except ValueError:
        body = resp.text[:500]
    out: dict[str, Any] = {"http_status": resp.status_code, "elapsed_ms": round(elapsed_ms, 1)}
    if resp.status_code >= 400:
        out["error"] = body.get("error") if isinstance(body, dict) else body
        interesting = {"x-csrf-token", "retry-after", "www-authenticate"}
        out["headers"] = {k: v for k, v in resp.headers.items() if k.lower() in interesting}
        return out
    if isinstance(body, dict) and "value" in body:
        out["count"] = body.get("@odata.count")
        out["returned"] = len(body["value"])
        out["rows"] = redact(body["value"])
        if "@odata.nextLink" in body:
            out["next_link"] = body["@odata.nextLink"]
    else:
        out["entity"] = redact(body)
    return out


def build_server(
    http_factory: Callable[[], httpx.AsyncClient] | None = None,
    client_secret: str | None = None,
) -> MCPServer:
    def default_http() -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=SapPackSettings().backend_url, timeout=15)

    reader = SapReader(
        (http_factory or default_http)(),
        AGENT_CLIENT_ID,
        client_secret or get_secret("agent-client"),
    )
    mcp = MCPServer(
        name="sap-odata",
        instructions=(
            "Read-only access to the SAP S/4HANA OData APIs used by the procurement portal. "
            "Use list_services/get_metadata to discover entity sets and fields, then "
            "query_entity with OData $filter syntax, e.g. \"PurchaseOrder eq '4500000001'\"."
        ),
    )

    @mcp.tool(annotations=READ_ONLY)
    def list_services() -> dict[str, Any]:
        """List SAP OData services and their entity sets with key fields."""
        return {
            "services": {
                svc: {es: list(keys) for es, keys in sets.items()} for svc, sets in SERVICES.items()
            }
        }

    @mcp.tool(annotations=READ_ONLY)
    async def get_metadata(service: str) -> dict[str, Any]:
        """Return the $metadata (entity sets, keys, property names and EDM types) of a service.
        Compare against what the application code expects to detect contract drift."""
        _check_target(service)
        started = time.perf_counter()
        resp = await reader.get(f"{ODATA_ROOT}/{service}/$metadata")
        out = _result(resp, (time.perf_counter() - started) * 1000)
        if resp.status_code == 200:
            out["metadata"] = resp.json()
            out.pop("entity", None)
        return out

    @mcp.tool(annotations=READ_ONLY)
    async def query_entity(
        service: str,
        entity_set: str,
        filter: str | None = None,
        select: str | None = None,
        orderby: str | None = None,
        top: int = 20,
        skip: int = 0,
        count: bool = True,
    ) -> dict[str, Any]:
        """Query an entity set with OData options. Returns rows, total count and, if the server
        paged the result, ``next_link`` (server-driven paging)."""
        _check_target(service, entity_set)
        _check_no_sensitive(filter=filter, orderby=orderby)
        params: dict[str, Any] = {"$top": max(0, min(top, MAX_TOP)), "$skip": max(0, skip)}
        if filter:
            params["$filter"] = filter
        if select:
            params["$select"] = select
        if orderby:
            params["$orderby"] = orderby
        if count:
            params["$count"] = "true"
        started = time.perf_counter()
        resp = await reader.get(f"{ODATA_ROOT}/{service}/{entity_set}", params=params)
        return _result(resp, (time.perf_counter() - started) * 1000)

    @mcp.tool(annotations=READ_ONLY)
    async def get_entity(service: str, entity_set: str, key: str) -> dict[str, Any]:
        """Read a single entity by key, e.g. key="'4500000001'" or
        key="PurchaseOrder='4500000001',PurchaseOrderItem='00010'"."""
        _check_target(service, entity_set)
        if not KEY_PATTERN.match(key):
            raise ToolInputError("key must look like 'value' or Field='value',Field2='value'")
        started = time.perf_counter()
        resp = await reader.get(f"{ODATA_ROOT}/{service}/{entity_set}({key})")
        return _result(resp, (time.perf_counter() - started) * 1000)

    @mcp.tool(annotations=READ_ONLY)
    async def probe(service: str, entity_set: str, repeat: int = 3) -> dict[str, Any]:
        """Call an entity set ``repeat`` times ($top=1) and report status codes and latency -
        useful to characterise intermittent failures or slowness."""
        _check_target(service, entity_set)
        results = []
        for _ in range(max(1, min(repeat, 10))):
            started = time.perf_counter()
            resp = await reader.get(f"{ODATA_ROOT}/{service}/{entity_set}", params={"$top": 1})
            results.append(
                {
                    "status": resp.status_code,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                    "retry_after": resp.headers.get("retry-after"),
                }
            )
        return {"service": service, "entity_set": entity_set, "calls": results}

    @mcp.tool(annotations=SESSION_STATE)
    async def csrf_fetch_check(service: str = "API_MATERIAL_DOCUMENT_SRV") -> dict[str, Any]:
        """Check that the gateway issues an x-csrf-token on a 'Fetch' request for a service.
        Writes no business data, but the gateway does create a short-lived session token."""
        _check_target(service)
        resp = await reader.get(
            f"{ODATA_ROOT}/{service}/{next(iter(SERVICES[service]))}",
            params={"$top": 0},
            headers={"x-csrf-token": "Fetch"},
        )
        token = resp.headers.get("x-csrf-token")
        return {
            "http_status": resp.status_code,
            "csrf_token_issued": bool(token),
            "note": "Token value withheld. Tokens are bound to the OAuth client and expire.",
        }

    @mcp.tool(annotations=READ_ONLY)
    async def whoami() -> dict[str, Any]:
        """Show the OAuth client and scopes this MCP server uses (always read-only)."""
        await reader.token()
        return {"client_id": reader.client_id, "granted_scopes": reader.granted_scopes.split()}

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP")
    parser.add_argument("--port", type=int, default=8402)
    args = parser.parse_args()
    server = build_server()
    if args.http:
        server.run("streamable-http", port=args.port)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
