"""Application configuration.

Reads settings from environment variables / .env (see .env.example).
Secrets are never hard-coded and never logged.
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the Generative Document Engine."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_secret_key: str = "change-me-in-env"  # overridden by APP_SECRET_KEY in .env
    # Application version stamped on every export manifest (spec 11)
    # and reported by GET /api/v1/ops/status (Fase 5, D27).
    app_version: str = "0.5.0"
    database_url: str = "postgresql+psycopg://gde_app@localhost:5432/gde"

    # --- Auth (Fase 1) ---
    # JWT signing key defaults to APP_SECRET_KEY; override with JWT_SECRET_KEY
    # to rotate independently.
    jwt_secret_key: str | None = None
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 1440  # 24 hours

    # --- Source storage (Fase 1) ---
    storage_dir: str = "storage"  # local storage adapter root (gitignored)
    max_upload_bytes: int = 10 * 1024 * 1024  # 10 MB per uploaded source file

    # --- AI provider (Fase 3) ---
    # No provider is configured by default (spec section 0.6). When
    # unset, provider-engine generation fails with a clear
    # provider_not_configured error; the local template-draft engine
    # (engine='template') works without any provider.
    ai_provider: str | None = None
    ai_model: str | None = None
    # Bounded retry for transient provider errors only (spec 7/14).
    generation_max_attempts: int = 3

    # --- Seed admin (Fase 1) ---
    # Read by `python -m app.scripts.seed_admin`. Never hard-code here.
    gde_admin_email: str | None = None
    gde_admin_password: str | None = None

    # --- MCP server (stdio transport) ---
    # The single user the MCP server acts as. The server fails fast at
    # startup when unset or when no such user exists in the database.
    # Every MCP action is recorded in the audit log as this user, and
    # the user's project roles are enforced exactly like the REST API.
    # NOTE: the env var is GDE_MCP_USER_EMAIL (validation_alias) —
    # pydantic-settings would otherwise look for MCP_USER_EMAIL.
    mcp_user_email: str | None = Field(default=None, validation_alias="GDE_MCP_USER_EMAIL")

    @property
    def jwt_key(self) -> str:
        return self.jwt_secret_key or self.app_secret_key


settings = Settings()
