"""PSS MCP server: a governed, read-only window from agents into the passenger service system.

Security posture (same as the SAP pack, see docs/adr/0002-agent-least-privilege.md):
  * authenticates with the ``ops-agent`` OAuth client, which the IdP only grants
    ``pss.read``. Agents cannot book, cancel or debit anything, even if prompted to;
  * personal data (e-mail, address, date of birth, card digits) is redacted at the source;
  * ids are validated before they are put into a URL.

Run (stdio): python -m breakfix.packs.tau_airline.pss_mcp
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

from .pss_api import AGENT_CLIENT_ID

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
SENSITIVE_FIELDS = frozenset({"email", "address", "dob", "last_four"})
ID = re.compile(r"^[A-Za-z0-9_]{1,40}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
IATA = re.compile(r"^[A-Z]{3}$")


class ToolInputError(ValueError):
    pass


def _check(pattern: re.Pattern[str], **values: str | None) -> None:
    for name, value in values.items():
        if value is not None and not pattern.match(value):
            raise ToolInputError(f"invalid {name}: {value!r}")


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if k in SENSITIVE_FIELDS else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


class PssReader:
    def __init__(self, http: httpx.AsyncClient, client_id: str, client_secret: str) -> None:
        self.http, self.client_id, self.client_secret = http, client_id, client_secret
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

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        resp = await self.http.get(
            path, params=params, headers={"Authorization": f"Bearer {await self.token()}"}
        )
        out: dict[str, Any] = {
            "http_status": resp.status_code,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        }
        try:
            body: Any = resp.json()
        except ValueError:
            body = resp.text[:500]
        out["error" if resp.status_code >= 400 else "body"] = redact(body)
        return out


def build_server(
    http_factory: Callable[[], httpx.AsyncClient] | None = None,
    client_secret: str | None = None,
) -> MCPServer:
    def default_http() -> httpx.AsyncClient:
        from .pack import TauAirlineSettings

        return httpx.AsyncClient(base_url=TauAirlineSettings().backend_url, timeout=15)

    reader = PssReader(
        (http_factory or default_http)(),
        AGENT_CLIENT_ID,
        client_secret or get_secret("agent-client"),
    )
    mcp = MCPServer(
        name="pss",
        instructions=(
            "Read-only access to the airline's passenger service system (PSS), the system of "
            "record behind the airline gateway. Start with api_meta for the API version and "
            "release notes, then read users, reservations and flights as the gateway sees them."
        ),
    )

    @mcp.tool(annotations=READ_ONLY)
    async def api_meta() -> dict[str, Any]:
        """PSS API version, conventions (time zone, currency) and recent release notes."""
        return await reader.get("/v1/meta")

    @mcp.tool(annotations=READ_ONLY)
    async def get_user(user_id: str) -> dict[str, Any]:
        """A user's profile as the PSS returns it: membership tier, payment methods,
        reservation ids. Personal data is redacted."""
        _check(ID, user_id=user_id)
        return await reader.get(f"/v1/users/{user_id}")

    @mcp.tool(annotations=READ_ONLY)
    async def get_reservation(reservation_id: str) -> dict[str, Any]:
        """A reservation as the PSS returns it (flights, prices paid, created_at, bags ...)."""
        _check(ID, reservation_id=reservation_id)
        return await reader.get(f"/v1/reservations/{reservation_id}")

    @mcp.tool(annotations=READ_ONLY)
    async def get_flight(flight_number: str, date: str | None = None) -> dict[str, Any]:
        """A flight's schedule, or one date of it (status, seats and fares) if ``date`` is set."""
        _check(ID, flight_number=flight_number)
        _check(DATE, date=date)
        if date:
            return await reader.get(f"/v1/flights/{flight_number}/dates/{date}")
        return await reader.get(f"/v1/flights/{flight_number}")

    @mcp.tool(annotations=READ_ONLY)
    async def search_flights(origin: str, destination: str, date: str) -> dict[str, Any]:
        """Direct flights between two airports on a date, with seats and fares."""
        _check(IATA, origin=origin, destination=destination)
        _check(DATE, date=date)
        return await reader.get(
            "/v1/flights", params={"origin": origin, "destination": destination, "date": date}
        )

    @mcp.tool(annotations=READ_ONLY)
    async def whoami() -> dict[str, Any]:
        """The OAuth client and scopes this MCP server uses (always read-only)."""
        await reader.token()
        return {"client_id": reader.client_id, "granted_scopes": reader.granted_scopes.split()}

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP")
    parser.add_argument("--port", type=int, default=8403)
    args = parser.parse_args()
    server = build_server()
    if args.http:
        server.run("streamable-http", port=args.port)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
