"""Portal BFF configuration (env prefix ``BFF_``)."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from breakfix.core.secrets import get_secret


class BffSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BFF_", extra="ignore")

    sap_base_url: str = "http://127.0.0.1:8200"
    client_id: str = "portal-bff"
    client_secret: str = Field(default_factory=lambda: get_secret("bff-client"))
    # OAuth scopes requested from the IdP for calls into SAP.
    sap_scopes: str = " ".join(
        [
            "API_PURCHASEORDER_PROCESS_SRV.read",
            "API_PRODUCT_SRV.read",
            "API_MATERIAL_DOCUMENT_SRV.read",
            "API_MATERIAL_DOCUMENT_SRV.write",
            "API_SUPPLIERINVOICE_PROCESS_SRV.read",
        ]
    )
    http_timeout_seconds: float = 10.0
    # Test hooks (harness only): POST /__admin/reset drops cached SAP sessions/tokens.
    enable_test_hooks: bool = False
    admin_token: str = Field(default_factory=lambda: get_secret("admin-token"))
