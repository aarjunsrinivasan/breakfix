"""Mock OAuth2 identity provider (stand-in for an enterprise OIDC IdP / SAP XSUAA).

* RS256-signed JWTs. Keys are persisted under ``var/keys`` so separate processes agree.
* OAuth2 ``client_credentials`` grant with per-client scope allowlists (least privilege):
  a client is only ever granted ``requested & allowed`` scopes.
* ``verify`` checks signature, issuer, audience and expiry.
* ``idp_router`` exposes ``/oauth/token`` and the JWKS; a pack backend mounts it.
"""

from __future__ import annotations

import hmac
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Form

ISSUER = "https://idp.breakfix.local"
A2A_AUDIENCE = "a2a-agents"
A2A_SCOPE = "a2a.invoke"
KEY_ID = "breakfix-idp-1"
JWKS_PATH = "/.well-known/jwks.json"
TOKEN_PATH = "/oauth/token"


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    secret: str
    audience: str
    allowed_scopes: frozenset[str] = field(default_factory=frozenset)


def core_clients(secret: Callable[[str], str]) -> list[OAuthClient]:
    """Clients the core needs: the commander and the harness may invoke A2A agents."""
    return [
        OAuthClient(
            "incident-commander", secret("commander-client"), A2A_AUDIENCE, frozenset({A2A_SCOPE})
        ),
        OAuthClient("harness", secret("harness-client"), A2A_AUDIENCE, frozenset({A2A_SCOPE})),
    ]


class KeyStore:
    """RSA key pair, persisted to disk (or kept in memory when ``directory`` is None)."""

    _lock = threading.Lock()

    def __init__(self, directory: Path | None) -> None:
        self.directory = directory
        self._private: rsa.RSAPrivateKey | None = None

    @property
    def private_key(self) -> rsa.RSAPrivateKey:
        if self._private is None:
            self._private = self._load_or_create()
        return self._private

    @property
    def public_key(self) -> rsa.RSAPublicKey:
        return self.private_key.public_key()

    def _load_or_create(self) -> rsa.RSAPrivateKey:
        with self._lock:
            path = self.directory / "idp_private.pem" if self.directory else None
            if path is not None and path.exists():
                key = serialization.load_pem_private_key(path.read_bytes(), password=None)
                assert isinstance(key, rsa.RSAPrivateKey)
                return key
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            if path is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(
                    key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    )
                )
                path.chmod(0o600)
            return key


class TokenIssuer:
    def __init__(
        self,
        keys: KeyStore,
        clients: dict[str, OAuthClient] | None = None,
        ttl_seconds: int = 3600,
    ) -> None:
        self.keys = keys
        self.clients = clients or {}
        self.ttl_seconds = ttl_seconds

    def client_credentials(self, client_id: str, secret: str, requested: set[str]) -> str:
        client = self.clients.get(client_id)
        if client is None or not hmac.compare_digest(client.secret, secret):
            raise AuthError(401, "invalid_client", "Client authentication failed")
        granted = requested & client.allowed_scopes if requested else set(client.allowed_scopes)
        return self.mint(client.client_id, client.audience, granted)

    def mint(self, subject: str, audience: str, scopes: set[str]) -> str:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "sub": subject,
            "aud": audience,
            "iat": now,
            "exp": now + self.ttl_seconds,
            "jti": uuid.uuid4().hex,
            "scope": " ".join(sorted(scopes)),
        }
        return jwt.encode(claims, self.keys.private_key, algorithm="RS256", headers={"kid": KEY_ID})

    def verify(self, token: str, audience: str) -> dict[str, Any]:
        try:
            claims: dict[str, Any] = jwt.decode(
                token, self.keys.public_key, algorithms=["RS256"], audience=audience, issuer=ISSUER
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthError(401, "invalid_token", "Token expired") from exc
        except jwt.InvalidTokenError as exc:
            raise AuthError(401, "invalid_token", f"Invalid token: {exc}") from exc
        return claims

    def jwks(self) -> dict[str, Any]:
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.keys.public_key, as_dict=True)
        return {"keys": [{**jwk, "kid": KEY_ID, "use": "sig", "alg": "RS256"}]}


class JwksVerifier:
    """Resource-server side verification against the IdP's published JWKS."""

    def __init__(self, jwks_url: str, audience: str) -> None:
        self._client = jwt.PyJWKClient(jwks_url, cache_keys=True)
        self.audience = audience

    def verify(self, token: str) -> dict[str, Any]:
        try:
            key = self._client.get_signing_key_from_jwt(token)
            claims: dict[str, Any] = jwt.decode(
                token, key.key, algorithms=["RS256"], audience=self.audience, issuer=ISSUER
            )
        except jwt.PyJWKClientError as exc:
            raise AuthError(503, "jwks_unavailable", f"Cannot fetch signing keys: {exc}") from exc
        except jwt.InvalidTokenError as exc:
            raise AuthError(401, "invalid_token", f"Invalid token: {exc}") from exc
        return claims


def token_scopes(claims: dict[str, Any]) -> set[str]:
    return set(str(claims.get("scope", "")).split())


def bearer_from_header(value: str | None) -> str:
    if not value or not value.lower().startswith("bearer "):
        raise AuthError(401, "invalid_request", "Missing bearer token")
    return value.split(" ", 1)[1].strip()


def idp_router(
    issuer: TokenIssuer, on_issue: Callable[[str, str], None] | None = None
) -> APIRouter:
    """``POST /oauth/token`` (client_credentials) and ``GET /.well-known/jwks.json``."""
    router = APIRouter()

    @router.post(TOKEN_PATH)
    async def token(
        grant_type: Annotated[str, Form()],
        client_id: Annotated[str, Form()],
        client_secret: Annotated[str, Form()],
        scope: Annotated[str, Form()] = "",
    ) -> dict[str, Any]:
        if grant_type != "client_credentials":
            raise AuthError(400, "unsupported_grant_type", "Only client_credentials is supported")
        access_token = issuer.client_credentials(client_id, client_secret, set(scope.split()))
        claims = issuer.verify(access_token, issuer.clients[client_id].audience)
        if on_issue:
            on_issue(client_id, claims["scope"])
        return {
            "access_token": access_token,
            "token_type": "bearer",
            "expires_in": issuer.ttl_seconds,
            "scope": claims["scope"],
        }

    @router.get(JWKS_PATH)
    async def jwks() -> dict[str, Any]:
        return issuer.jwks()

    return router
