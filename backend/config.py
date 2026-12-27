"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Typed runtime settings with safe defaults."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_env: str = "development"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_base_url: str = "http://localhost:8000"
    cors_allowed_origins: str = "http://localhost:8501,http://localhost:8502"
    max_request_size_bytes: int = 1_048_576
    public_rate_limit_per_min: int = 120

    # Operator & Webhook Auth
    ops_auth_enabled: bool = False
    operator_api_key: str = ""
    admin_api_key: str = ""
    webhook_secret: str = ""

    # Database
    database_url: str = "sqlite:///./ndr_rescue.db"

    # TMS Sandbox API
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_rate_limit_per_min: int = 25
    tms_timeout_seconds: float = 15.0
    tms_max_retries: int = 5

    # LLM Provider
    llm_provider: str = "none"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_base_url: str = ""
    llm_cost_per_1k_input_inr: float = 0.012
    llm_cost_per_1k_output_inr: float = 0.05

    # Operational policies & Background workers
    ops_contact_phone: str = "+91-124-555-0199"
    max_reminders: int = 1
    reminder_delay_minutes: int = 60
    reminder_poll_interval_seconds: int = 60
    ndr_poll_interval_seconds: int = 120
    enable_background_workers: bool = False
    shipment_cache_ttl_seconds: int = 60
    default_currency: str = "INR"
    messaging_cost_per_conv_inr: float = 0.35
    rto_avoided_cost_inr: float = 175.0
    pilot_pack_dir: str = str(BASE_DIR / "pilot_pack")

    @property
    def is_live_tms(self) -> bool:
        key = (self.tms_api_key or "").strip()
        return bool(key) and key != "your_tms_sandbox_key_here"

    @property
    def is_llm_enabled(self) -> bool:
        return (
            self.llm_provider.lower() in {"openai", "gemini"}
            and bool((self.llm_api_key or "").strip())
        )

    @property
    def auth_required(self) -> bool:
        return bool(
            self.ops_auth_enabled
            or (self.operator_api_key or "").strip()
            or (self.admin_api_key or "").strip()
        )

    @property
    def allowed_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in (self.cors_allowed_origins or "").split(",")
            if origin.strip()
        ]


def validate_production_settings(settings: Settings) -> None:
    """Fail closed until tenant-aware production security is implemented."""
    if settings.app_env.strip().lower() != "production":
        return

    raise RuntimeError(
        "Production deployment is blocked: tenant-aware employee/session "
        "authentication, per-company webhook credentials, and per-company "
        "TMS integration must be implemented before production is enabled."
    )

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
