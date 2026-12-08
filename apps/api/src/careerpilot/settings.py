"""Environment-based configuration. Every value comes from CP_* environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CP_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"

    # Runtime connection (non-owner role, subject to row-level security).
    database_url: str
    # Owner connection, read only by migrations (migrations/env.py); unused at runtime.
    migration_database_url: str | None = None
    # Role the runtime connects as; migrations grant privileges to it.
    app_db_role: str = Field(default="careerpilot_app", pattern=r"^[a-z_][a-z0-9_]{0,62}$")

    cookie_secure: bool = True
    session_idle_days: int = Field(default=14, ge=1)
    session_absolute_days: int = Field(default=30, ge=1)
    approval_ttl_hours: int = Field(default=24, ge=1)

    # Account lockout: this many failed logins for one email within the window locks it.
    login_max_failures: int = Field(default=5, ge=1)
    login_lockout_minutes: int = Field(default=15, ge=1)
    # Per-client-IP limits (behind a reverse proxy, uvicorn --proxy-headers provides the IP).
    ip_login_limit: int = Field(default=20, ge=1)
    ip_login_window_minutes: int = Field(default=5, ge=1)
    ip_register_limit: int = Field(default=10, ge=1)
    ip_register_window_minutes: int = Field(default=60, ge=1)
    # Sensitive changes need a password re-entry within this many minutes.
    reauth_window_minutes: int = Field(default=10, ge=1)

    # Public origin of the web app; OAuth callbacks come back through its /api proxy.
    public_web_url: str = "http://localhost:3000"
    # Sign in with Google is enabled only when both are set (Google Cloud OAuth client,
    # redirect URI <public_web_url>/api/v1/auth/google/callback).
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # Gmail (ADR-0017) uses the same Google client, redirect URI
    # <public_web_url>/api/v1/integrations/gmail/callback, and needs an encryption key for the
    # tokens: `id:base64-32-bytes`, comma separated, the first one encrypts. Never commit it.
    token_keys: SecretStr | None = None

    # Uploaded files (a Docker volume in Compose). Created on first write.
    storage_dir: str = "./var/storage"
    # ClamAV daemon. Required in production; without it, development marks files "not scanned".
    clamav_host: str | None = None
    clamav_port: int = Field(default=3310, ge=1, le=65535)

    # CV and letter PDFs (ADR-0004). Tectonic runs in untrusted mode; in production the
    # package bundle is baked into the image and `only_cached` keeps it off the network.
    tectonic_bin: str = "tectonic"
    tectonic_only_cached: bool = False
    tectonic_timeout_seconds: float = Field(default=90.0, gt=0)

    # AI features (Anthropic API). Off when no key is set; never commit the key.
    anthropic_api_key: SecretStr | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    # Per-user spending cap on model calls, per calendar month (UTC).
    llm_monthly_budget_usd: float = Field(default=5.0, ge=0)

    log_level: str = "INFO"
    log_json: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment


def google_redirect_uri(settings: Settings) -> str:
    return f"{settings.public_web_url.rstrip('/')}/api/v1/auth/google/callback"


def gmail_redirect_uri(settings: Settings) -> str:
    return f"{settings.public_web_url.rstrip('/')}/api/v1/integrations/gmail/callback"
