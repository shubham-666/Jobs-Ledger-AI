from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "CareerPilot AI"
    app_version: str = "1.0.0"
    environment: Literal["development", "staging", "production"] = "development"
    database_url: str = "sqlite:////tmp/careerpilot.db" if os.environ.get("VERCEL") else "sqlite:///./careerpilot.db"
    backup_dir: str = "/tmp/careerpilot_backups" if os.environ.get("VERCEL") else "./backups"
    document_dir: str = "/tmp/careerpilot_documents" if os.environ.get("VERCEL") else "./documents"

    # Security & Domain Allowlist (Requirement C)
    allowed_external_domains: list[str] = Field(
        default_factory=lambda: [
            "boards.greenhouse.io",
            "jobs.lever.co",
            "jobs.ashbyhq.com",
            "myworkdayjobs.com",
            "www.linkedin.com",
            "www.indeed.com",
            "remotive.com",
            "www.arbeitnow.com",
            "www.themuse.com",
            "jobicy.com",
            "remoteok.com",
            "boards-api.greenhouse.io",
            "api.lever.co",
            "gmail.googleapis.com",
            "careers.example.com",
        ]
    )
    system_prompt_canary: str = "CAREERPILOT_INTERNAL_SYSTEM_PROMPT_V1"

    # Cost & Resource Management Defaults (Requirement D)
    default_daily_budget_usd: float = 10.0
    default_monthly_budget_usd: float = 150.0
    default_agent_budget_usd: float = 25.0
    default_token_limit: int = 500_000
    budget_alert_threshold_pct: float = 0.8

    # Email Quotas (Requirement G)
    daily_email_quota: int = 50
    hourly_email_quota: int = 15

    # Privacy & Retention (Requirement J)
    default_retention_days: int = 90
    backup_retention_days: int = 30

    # Durable Workflow Defaults (Requirement I)
    default_max_retries: int = 3
    base_backoff_seconds: float = 1.0
    approval_ttl_hours: int = 24

    model_config = {"env_prefix": "CAREERPILOT_", "extra": "ignore"}

    def ensure_dirs(self) -> None:
        Path(self.backup_dir).mkdir(parents=True, exist_ok=True)
        Path(self.document_dir).mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
