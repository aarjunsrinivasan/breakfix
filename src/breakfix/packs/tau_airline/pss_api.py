"""Shared constants of the passenger service system (PSS) API: OAuth clients and scopes."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from breakfix.idp.auth import OAuthClient

PSS_AUDIENCE = "pss"
READ_SCOPE = "pss.read"
WRITE_SCOPE = "pss.write"
GATEWAY_CLIENT_ID = "airline-gateway"
AGENT_CLIENT_ID = "ops-agent"

# The airline's canonical clock: naive Eastern time, fixed UTC-5 (as in tau2-bench).
EASTERN = timezone(timedelta(hours=-5), "EST")
NOW = datetime(2024, 5, 15, 15, 0, 0)


def pss_clients(secret: Callable[[str], str]) -> list[OAuthClient]:
    """The gateway may read and write; agents only ever get the read scope."""
    return [
        OAuthClient(
            GATEWAY_CLIENT_ID,
            secret("gateway-client"),
            PSS_AUDIENCE,
            frozenset({READ_SCOPE, WRITE_SCOPE}),
        ),
        OAuthClient(AGENT_CLIENT_ID, secret("agent-client"), PSS_AUDIENCE, frozenset({READ_SCOPE})),
    ]
