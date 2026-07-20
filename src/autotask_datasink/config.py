"""Environment-driven configuration."""

from __future__ import annotations

import logging

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration is read from the environment / a local .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Autotask API credentials ---
    autotask_username: str = ""
    autotask_secret: str = ""
    autotask_integration_code: str = ""
    # Optional override; when empty the zone is auto-detected.
    autotask_api_base_url: str = ""

    # --- Database ---
    database_url: str = "postgresql://autotask:autotask@localhost:5432/autotask"
    readonly_database_url: str = ""

    # --- Sync behaviour ---
    # Comma-separated list; empty means "all registered entities".
    sync_entities: str = ""
    autotask_page_size: int = 500
    incremental_lookback_days: int = 30

    # --- Scheduler ---
    enable_scheduler: bool = False
    full_sync_cron: str = "0 2 * * *"
    incremental_sync_cron: str = "*/15 * * * *"

    # --- Logging ---
    log_level: str = "INFO"

    def selected_entities(self) -> list[str] | None:
        """Return the explicit entity list, or None to mean 'all'."""
        names = [e.strip() for e in self.sync_entities.split(",") if e.strip()]
        return names or None

    def readonly_dsn(self) -> str:
        return self.readonly_database_url or self.database_url

    def require_autotask_credentials(self) -> None:
        missing = [
            name
            for name, value in (
                ("AUTOTASK_USERNAME", self.autotask_username),
                ("AUTOTASK_SECRET", self.autotask_secret),
                ("AUTOTASK_INTEGRATION_CODE", self.autotask_integration_code),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(
                "Missing Autotask credentials: " + ", ".join(missing) + ". "
                "Set them in your environment or .env file."
            )


_settings: Settings | None = None


def get_settings() -> Settings:
    """Return a cached Settings instance."""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def configure_logging(level: str | None = None) -> None:
    logging.basicConfig(
        level=(level or get_settings().log_level).upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
