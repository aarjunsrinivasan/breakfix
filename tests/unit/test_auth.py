import time

import jwt
import pytest

from breakfix.idp.auth import AuthError, KeyStore, TokenIssuer, core_clients, token_scopes
from breakfix.packs.sap_p2p.sap_api import ALL_SAP_READ, SAP_AUDIENCE, sap_clients
from breakfix.packs.sap_p2p.stack import fixed_secret

AGENT_SECRET = fixed_secret("agent-client")


@pytest.fixture(scope="module")
def issuer():
    clients = [*core_clients(fixed_secret), *sap_clients(fixed_secret)]
    return TokenIssuer(KeyStore(None), {c.client_id: c for c in clients})


def test_scopes_are_intersection_of_requested_and_allowed(issuer):
    tok = issuer.client_credentials(
        "debug-agent", AGENT_SECRET, {"API_PURCHASEORDER_PROCESS_SRV.read", "X.write"}
    )
    assert token_scopes(issuer.verify(tok, SAP_AUDIENCE)) == {"API_PURCHASEORDER_PROCESS_SRV.read"}


def test_agent_client_never_gets_write_scopes(issuer):
    tok = issuer.client_credentials("debug-agent", AGENT_SECRET, set())
    scopes = token_scopes(issuer.verify(tok, SAP_AUDIENCE))
    assert scopes == ALL_SAP_READ
    assert not any(s.endswith(".write") for s in scopes)


def test_bad_secret_and_wrong_audience(issuer):
    with pytest.raises(AuthError) as e:
        issuer.client_credentials("debug-agent", "nope", set())
    assert e.value.status == 401
    tok = issuer.client_credentials("harness", fixed_secret("harness-client"), set())
    with pytest.raises(AuthError):
        issuer.verify(tok, SAP_AUDIENCE)  # a2a token is not valid for SAP


def test_expired_token_rejected(issuer):
    expired = TokenIssuer(issuer.keys, ttl_seconds=-10).mint("x", SAP_AUDIENCE, set())
    with pytest.raises(AuthError, match="expired"):
        issuer.verify(expired, SAP_AUDIENCE)


def test_jwks_contains_kid_and_verifies(issuer):
    jwks = issuer.jwks()
    tok = issuer.mint("x", SAP_AUDIENCE, {"a"})
    assert jwt.get_unverified_header(tok)["kid"] == jwks["keys"][0]["kid"]
    key = jwt.PyJWK(jwks["keys"][0]).key
    assert jwt.decode(tok, key, algorithms=["RS256"], audience=SAP_AUDIENCE)["exp"] > time.time()
