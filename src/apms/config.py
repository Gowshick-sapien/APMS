"""Runtime configuration settings for APMS - Autonomous Portfolio Management System."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment and deterministic simulation baseline settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Core System Versions & Identity
    simulation_run_id: str = Field(default="RUN-V1-20261203")
    base_currency: str = Field(default="INR")
    policy_version: str = Field(default="1.0.0")
    data_schema_version: str = Field(default="1.0.0")

    # Deterministic Adaptive Trigger & Governance Thresholds (Spec Section 7.1)
    approach_limit_ratio: float = Field(default=0.90, gt=0.0, le=1.0)
    shock_zscore_threshold: float = Field(default=2.5, gt=0.0)
    cash_drag_threshold: float = Field(default=0.03, ge=0.0, le=1.0)
    periodic_review_interval: int = Field(default=20, ge=1)
    drawdown_warning_ratio: float = Field(default=0.85, gt=0.0, le=1.0)
    min_rebalance_notional_pct: float = Field(default=0.01, ge=0.0, le=0.5)
    max_execution_staleness_sessions: int = Field(default=0, ge=0)
    stress_rate_shock_bps: int = Field(default=100, ge=0)
    stress_spread_shock_bps: int = Field(default=150, ge=0)

    # Persistence & Transport Topology
    database_url: str = Field(
        default="postgresql+psycopg://apms:apms@localhost:5432/apms",
        validation_alias="DATABASE_URL",
    )
    kafka_bootstrap_servers: str = Field(
        default="localhost:9092",
        validation_alias="KAFKA_BOOTSTRAP_SERVERS",
    )
    event_bus_backend: Literal["memory", "kafka"] = Field(
        default="memory",
        validation_alias="EVENT_BUS_BACKEND",
    )

    # Governance Security Boundary (never exposed to proposing/deliberating agents)
    apms_auth_hmac_secret: SecretStr = Field(
        default=SecretStr("apms-dev-local-hmac-secret-replace-for-prod"),
        validation_alias="APMS_AUTH_HMAC_SECRET",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached process-wide runtime configuration."""
    return Settings()
