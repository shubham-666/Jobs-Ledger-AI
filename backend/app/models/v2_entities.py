from __future__ import annotations

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from app.core.database import Base
from app.models.entities import new_id, utcnow


class UserAccount(Base):
    __tablename__ = "user_accounts"

    id = Column(String(64), primary_key=True, default=new_id)
    email = Column(String(256), unique=True, nullable=False, index=True)
    password_hash = Column(String(512), nullable=False)
    role = Column(String(32), default="candidate", nullable=False)  # candidate, admin
    email_verified = Column(Boolean, default=False, nullable=False)
    verification_token = Column(String(128), nullable=True)
    reset_token = Column(String(128), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class UserSession(Base):
    __tablename__ = "user_sessions"

    id = Column(String(64), primary_key=True, default=new_id)
    user_id = Column(String(64), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    jti = Column(String(128), unique=True, nullable=False)
    revoked = Column(Boolean, default=False, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class CandidateFact(Base):
    __tablename__ = "candidate_facts"

    id = Column(String(64), primary_key=True, default=new_id)
    user_id = Column(String(64), nullable=False, default="default-user", index=True)
    candidate_id = Column(String(64), nullable=False, default="default-candidate", index=True)
    category = Column(String(64), nullable=False)  # skill, experience, education, authorization, preference, certification
    fact_key = Column(String(128), nullable=False)
    value_json = Column(JSON, nullable=False)
    source = Column(String(128), nullable=False)  # user_input, resume_parse, ai_suggestion, verified_doc
    verification_status = Column(String(32), default="user_unverified", nullable=False)
    # verified, user_unverified, ai_suggestion, unknown
    confidence = Column(Float, default=1.0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FactCorrectionHistory(Base):
    __tablename__ = "fact_correction_history"

    id = Column(String(64), primary_key=True, default=new_id)
    fact_id = Column(String(64), ForeignKey("candidate_facts.id", ondelete="CASCADE"), nullable=False)
    previous_value = Column(JSON, nullable=True)
    new_value = Column(JSON, nullable=False)
    previous_status = Column(String(32), nullable=True)
    new_status = Column(String(32), nullable=False)
    changed_by = Column(String(128), nullable=False)
    reason = Column(Text, default="", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class JobSourceRegistry(Base):
    __tablename__ = "job_source_registry"

    id = Column(String(64), primary_key=True, default=new_id)
    source_name = Column(String(128), unique=True, nullable=False)
    integration_type = Column(String(64), nullable=False)  # official_api, authorized_feed, browser_compliant
    api_docs_url = Column(String(512), nullable=True)
    tos_url = Column(String(512), nullable=False)
    automation_permitted = Column(Boolean, default=True, nullable=False)
    suspended = Column(Boolean, default=False, nullable=False)
    rate_limit_per_min = Column(Integer, default=30, nullable=False)
    source_health = Column(String(32), default="healthy", nullable=False)
    last_verified_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)


class CountryRiskSnapshot(Base):
    __tablename__ = "country_risk_snapshots"

    id = Column(String(64), primary_key=True, default=new_id)
    country_code = Column(String(8), nullable=False, index=True)
    country_name = Column(String(128), nullable=False)
    risk_level = Column(String(32), nullable=False)  # low, moderate, high, conflict_zone
    excluded_by_policy = Column(Boolean, default=False, nullable=False)
    manual_review_required = Column(Boolean, default=False, nullable=False)
    source_url = Column(String(512), nullable=False)
    published_at = Column(DateTime(timezone=True), nullable=False)
    last_checked_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    effective_date = Column(DateTime(timezone=True), nullable=False)


class JobMatchEvaluation(Base):
    __tablename__ = "job_match_evaluations"

    id = Column(String(64), primary_key=True, default=new_id)
    job_id = Column(String(64), ForeignKey("job_postings.id", ondelete="CASCADE"), nullable=False)
    candidate_id = Column(String(64), nullable=False, default="default-candidate")
    total_score = Column(Float, nullable=False)
    min_threshold = Column(Float, default=80.0, nullable=False)
    breakdown_json = Column(JSON, nullable=False)
    matched_skills = Column(JSON, default=list, nullable=False)
    missing_skills = Column(JSON, default=list, nullable=False)
    experience_gap_years = Column(Float, default=0.0, nullable=False)
    eligible = Column(Boolean, nullable=False)
    eligibility_reasons = Column(JSON, default=list, nullable=False)
    recommendation = Column(String(32), nullable=False)  # apply, review, reject
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class InterviewRecord(Base):
    __tablename__ = "interview_records"
    __table_args__ = (UniqueConstraint("calendar_event_uid", name="uq_calendar_event_uid"),)

    id = Column(String(64), primary_key=True, default=new_id)
    user_id = Column(String(64), nullable=False, default="default-user")
    application_id = Column(String(64), nullable=False)
    round_num = Column(Integer, default=1, nullable=False)
    stage_name = Column(String(128), nullable=False)
    scheduled_at = Column(DateTime(timezone=True), nullable=False)
    meeting_link = Column(String(512), nullable=True)
    calendar_event_uid = Column(String(128), nullable=False)
    feedback = Column(Text, default="", nullable=False)
    outcome = Column(String(32), default="scheduled", nullable=False)  # scheduled, passed, rejected, offer
    offer_amount_usd = Column(Float, nullable=True)
    negotiation_status = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class AgentRunLog(Base):
    __tablename__ = "agent_run_logs"

    id = Column(String(64), primary_key=True, default=new_id)
    agent_name = Column(String(128), nullable=False, index=True)
    input_json = Column(JSON, nullable=False)
    output_json = Column(JSON, nullable=False)
    status = Column(String(32), default="success", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
