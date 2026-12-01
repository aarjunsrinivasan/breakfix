"""Airline gateway configuration (env prefix ``GATEWAY_``)."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from breakfix.core.secrets import get_secret


class GatewaySettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GATEWAY_", extra="ignore")

    pss_base_url: str = "http://127.0.0.1:8200"
    client_id: str = "airline-gateway"
    client_secret: str = Field(default_factory=lambda: get_secret("gateway-client"))
    pss_scopes: str = "pss.read pss.write"
    http_timeout_seconds: float = 10.0
    # Test hooks (harness only): POST /__admin/reset drops the cached PSS token.
    enable_test_hooks: bool = False
    admin_token: str = Field(default_factory=lambda: get_secret("admin-token"))
