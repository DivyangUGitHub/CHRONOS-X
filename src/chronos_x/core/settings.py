from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CHRONOS_", env_file=ROOT / ".env", extra="ignore")

    env: str = "local"
    database_url: str = "postgresql+psycopg://chronos_owner:change-me@127.0.0.1:5432/chronos"
    # Runtime roles created by `chronos db-roles`. Neither owns tables nor bypasses row security.
    app_database_url: str | None = None
    worker_database_url: str | None = None
    demo_auth: bool = True
    data_dir: Path = ROOT / "data"
    session_idle_minutes: int = 30
    session_absolute_hours: int = 12
    step_up_minutes: int = 15  # exports, approvals and access changes need a proof this recent
    max_upload_bytes: int = 25 * 1024 * 1024
    max_upload_rows: int = 250_000
    max_horizon_days: int = 90
    lease_seconds: int = 30
    worker_threads: int = 2
    metrics_token: str | None = None  # enables GET /metrics for a scraper that presents it
    worker_metrics_port: int | None = None  # loopback only
    otel_endpoint: str | None = None
    kafka_bootstrap: str = "127.0.0.1:19092"
    # OpenID Connect. All four are needed; demo_auth should then be false.
    oidc_issuer: str | None = None
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""
    pg_exec: str = "docker compose exec -T postgres"  # prefix for pg_dump and pg_restore

    @model_validator(mode="after")
    def _no_demo_auth_in_production(self) -> "Settings":
        if self.env == "production" and self.demo_auth:
            raise ValueError("demo authentication must be disabled in production")
        if self.oidc_issuer and not (
            self.oidc_client_id and self.oidc_client_secret and self.oidc_redirect_uri
        ):
            raise ValueError("OIDC needs client id, client secret and redirect URI")
        return self

    def url_for(self, role: str) -> str:
        """Connection URL for 'app' or 'worker'. There is no silent fallback to the table owner."""
        url = self.app_database_url if role == "app" else self.worker_database_url
        if not url:
            raise RuntimeError(f"CHRONOS_{role.upper()}_DATABASE_URL is not set; run scripts/setup")
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
