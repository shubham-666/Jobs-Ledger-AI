"""Additive SQLAlchemy models for Global Job Discovery & Company Career Site Intelligence."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, JSON, String, Text

from app.core.database import Base
from app.models.entities import new_id, utcnow


class GlobalJobSource(Base):
    __tablename__ = "global_job_sources"

    source_id = Column(String(64), primary_key=True)
    display_name = Column(String(128), nullable=False)
    region = Column(String(32), nullable=False)
    status = Column(String(64), nullable=False)
    api_available = Column(Boolean, default=False, nullable=False)
    terms_url = Column(String(512), default="", nullable=False)
    collection_permission = Column(Boolean, default=False, nullable=False)
    browser_automation_permission = Column(Boolean, default=False, nullable=False)
    application_submission_permission = Column(Boolean, default=False, nullable=False)
    rate_limit_per_min = Column(Integer, default=30, nullable=False)
    source_health = Column(String(32), default="healthy", nullable=False)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    last_permission_review_date = Column(String(32), default="", nullable=False)


class DiscoveredCompany(Base):
    __tablename__ = "discovered_companies"

    domain = Column(String(256), primary_key=True)
    company_name = Column(String(256), nullable=False)
    career_page_url = Column(String(512), nullable=True)
    ats_provider = Column(String(64), nullable=True)
    board_id = Column(String(128), nullable=True)
    collection_allowed = Column(Boolean, default=False, nullable=False)
    permission_status = Column(String(64), default="PERMISSION_UNKNOWN", nullable=False)
    health_status = Column(String(32), default="healthy", nullable=False)
    known_job_hashes = Column(JSON, default=dict, nullable=False)
    last_verified_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DiscoverySyncRun(Base):
    __tablename__ = "discovery_sync_runs"

    id = Column(String(64), primary_key=True, default=new_id)
    source_id = Column(String(64), nullable=False, index=True)
    status = Column(String(32), nullable=False)  # ok, failed, skipped, dead_lettered
    jobs_fetched = Column(Integer, default=0, nullable=False)
    unique_jobs = Column(Integer, default=0, nullable=False)
    cursor = Column(String(256), nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
