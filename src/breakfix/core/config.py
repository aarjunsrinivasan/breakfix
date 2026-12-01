"""Core settings. Every field can be overridden with a ``BREAKFIX_<FIELD>`` env var.

Pack-specific settings (backend URLs etc.) live in the pack, under their own prefix.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BREAKFIX_", env_file=".env", extra="ignore")

    # --- scenario pack (see breakfix.core.pack) ------------------------------
    pack: str = "tau_airline"

    # --- harness API / identity provider -------------------------------------
    api_url: str = "http://127.0.0.1:8300"
    # Optional bearer token for the harness API. Required for remote callers that start runs;
    # loopback callers may run without it (local development).
    api_token: str | None = None
    cors_origins: list[str] = Field(default_factory=list)
    # OAuth2 token endpoint + JWKS used for agent-to-agent auth (hosted by the pack backend).
    idp_url: str = "http://127.0.0.1:8200"

    # --- data / state ----------------------------------------------------------
    # Relative to the current directory so an installed package does not write into
    # site-packages.
    var_dir: Path = Path("var")
    data_seed: int = 42

    # --- agent runtime ---------------------------------------------------------
    model: str = "claude-opus-5-5"
    effort: str = "high"
    max_turns: int = 40
    max_budget_usd: float = 3.0
    startup_timeout_s: float = 30.0
    # A run that exceeds this is stopped and recorded as failed, so one hung run cannot
    # block the harness (runs go one at a time: faults are global to the environment).
    run_timeout_s: float = 1200.0

    @field_validator("var_dir")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        # Child processes (MCP servers, agents) may run with a different cwd.
        return value.expanduser().resolve()

    @property
    def telemetry_dir(self) -> Path:
        return self.var_dir / "telemetry"

    @property
    def runs_dir(self) -> Path:
        return self.var_dir / "runs"

    @property
    def keys_dir(self) -> Path:
        return self.var_dir / "keys"

    @property
    def secrets_dir(self) -> Path:
        return self.var_dir / "secrets"


@lru_cache
def get_settings() -> Settings:
    return Settings()
