from __future__ import annotations

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    JSON,
)
from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


class ControlState(Base):
    __tablename__ = "control_state"

    id = Column(Integer, primary_key=True, default=1)
    global_status = Column(String(32), default="stopped", nullable=False)  # running, paused, stopped, killed
    emergency_kill_switch = Column(Boolean, default=False, nullable=False)
    permission_mode = Column(String(32), default="supervised", nullable=False)  # manual, supervised, autonomous
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AgentConfig(Base):
    __tablename__ = "agent_configs"

    id = Column(String(64), primary_key=True)
    name = Column(String(128), nullable=False, unique=True)
    role = Column(String(128), nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    status = Column(String(32), default="stopped", nullable=False)  # running, paused, stopped
    allowed_tools = Column(JSON, default=list, nullable=False)  # least-privilege tool list
    budget_limit_usd = Column(Float, default=25.0, nullable=False)
    spend_usd = Column(Float, default=0.0, nullable=False)
    token_limit = Column(Integer, default=500000, nullable=False)
    tokens_used = Column(Integer, default=0, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PermissionRule(Base):
    __tablename__ = "permission_rules"

    action_type = Column(String(64), primary_key=True)
    manual_policy = Column(String(32), nullable=False)  # require_approval, auto, deny
    supervised_policy = Column(String(32), nullable=False)
    autonomous_policy = Column(String(32), nullable=False)
    always_require_human_approval = Column(Boolean, default=False, nullable=False)
    description = Column(Text, default="", nullable=False)


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id = Column(String(64), primary_key=True, default=new_id)
    action_type = Column(String(64), nullable=False)
    agent_name = Column(String(128), nullable=False)
    target_entity = Column(String(256), nullable=False)
    payload_json = Column(JSON, nullable=False)
    payload_hash = Column(String(128), nullable=False)
    reason = Column(Text, default="", nullable=False)
    status = Column(String(32), default="pending", nullable=False)  # pending, approved, rejected, expired
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    decided_by = Column(String(128), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decision_note = Column(Text, nullable=True)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id = Column(String(64), primary_key=True, default=new_id)
    workflow_type = Column(String(64), nullable=False)
    agent_name = Column(String(128), nullable=False)
    idempotency_key = Column(String(128), unique=True, nullable=False)
    status = Column(String(32), default="pending", nullable=False)
    # pending, running, waiting_approval, paused, completed, failed, cancelled, needs_reconciliation
    current_step = Column(String(128), default="init", nullable=False)
    retry_count = Column(Integer, default=0, nullable=False)
    max_retries = Column(Integer, default=3, nullable=False)
    state_json = Column(JSON, default=dict, nullable=False)
    error_message = Column(Text, nullable=True)
    scheduled_for = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class WorkflowCheckpoint(Base):
    __tablename__ = "workflow_checkpoints"

    id = Column(String(64), primary_key=True, default=new_id)
    workflow_id = Column(String(64), ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    step_name = Column(String(128), nullable=False)
    sequence_num = Column(Integer, nullable=False)
    state_snapshot = Column(JSON, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class DeadLetterItem(Base):
    __tablename__ = "dead_letter_items"

    id = Column(String(64), primary_key=True, default=new_id)
    workflow_id = Column(String(64), nullable=False)
    activity_name = Column(String(128), nullable=False)
    payload_json = Column(JSON, default=dict, nullable=False)
    error_message = Column(Text, nullable=False)
    retry_count = Column(Integer, default=0, nullable=False)
    resolved = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class BudgetConfig(Base):
    __tablename__ = "budget_config"

    id = Column(Integer, primary_key=True, default=1)
    daily_budget_usd = Column(Float, default=10.0, nullable=False)
    monthly_budget_usd = Column(Float, default=150.0, nullable=False)
    token_limit_daily = Column(Integer, default=500000, nullable=False)
    alert_threshold_pct = Column(Float, default=0.8, nullable=False)
    auto_pause_on_threshold = Column(Boolean, default=True, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class UsageMetric(Base):
    __tablename__ = "usage_metrics"

    id = Column(String(64), primary_key=True, default=new_id)
    agent_name = Column(String(128), nullable=False)
    category = Column(String(64), nullable=False)
    # llm, browser, cloud_compute, db_storage, email_api, failed_workflow
    model_name = Column(String(128), nullable=True)
    tokens_in = Column(Integer, default=0, nullable=False)
    tokens_out = Column(Integer, default=0, nullable=False)
    cost_usd = Column(Float, default=0.0, nullable=False)
    units = Column(Float, default=0.0, nullable=False)
    workflow_id = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class JobPosting(Base):
    __tablename__ = "job_postings"

    id = Column(String(64), primary_key=True, default=new_id)
    title = Column(String(256), nullable=False)
    company = Column(String(256), nullable=False)
    company_website = Column(String(512), nullable=True)
    application_url = Column(String(512), nullable=False)
    location = Column(String(256), default="Remote", nullable=False)
    salary_min = Column(Float, nullable=True)
    salary_max = Column(Float, nullable=True)
    description = Column(Text, nullable=False)
    posted_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    url_status_code = Column(Integer, default=200, nullable=False)
    status = Column(String(32), default="active", nullable=False)  # active, expired, duplicate, suspicious, scam
    quality_score = Column(Float, default=1.0, nullable=False)
    fraud_confidence = Column(Float, default=0.0, nullable=False)
    fraud_flags = Column(JSON, default=list, nullable=False)
    fraud_evidence = Column(JSON, default=list, nullable=False)
    content_hash = Column(String(128), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id = Column(String(64), primary_key=True, default=new_id)
    candidate_id = Column(String(64), default="default-candidate", nullable=False)
    doc_type = Column(String(32), nullable=False)  # resume, cover_letter
    version_num = Column(Integer, default=1, nullable=False)
    format = Column(String(16), nullable=False)  # pdf, docx
    file_path = Column(String(512), nullable=False)
    is_original = Column(Boolean, default=False, nullable=False)
    facts_hash = Column(String(128), nullable=False)
    qa_passed = Column(Boolean, default=False, nullable=False)
    qa_report = Column(JSON, default=dict, nullable=False)
    deleted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ApplicationRecord(Base):
    __tablename__ = "application_records"

    id = Column(String(64), primary_key=True, default=new_id)
    job_id = Column(String(64), ForeignKey("job_postings.id"), nullable=False)
    candidate_id = Column(String(64), default="default-candidate", nullable=False)
    resume_version_id = Column(String(64), ForeignKey("document_versions.id"), nullable=False)
    idempotency_key = Column(String(128), unique=True, nullable=False)
    status = Column(String(32), default="drafted", nullable=False)
    # drafted, validated, submitted, needs_reconciliation, failed
    pre_submission_snapshot = Column(JSON, default=dict, nullable=False)
    validation_checks = Column(JSON, default=dict, nullable=False)
    confirmation_evidence = Column(JSON, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EmailIntegration(Base):
    __tablename__ = "email_integration"

    id = Column(Integer, primary_key=True, default=1)
    provider = Column(String(32), default="gmail", nullable=False)
    oauth_connected = Column(Boolean, default=False, nullable=False)
    account_email = Column(String(256), nullable=True)
    token_ref = Column(String(128), nullable=True)  # opaque reference, never raw secret
    sent_today = Column(Integer, default=0, nullable=False)
    sent_this_hour = Column(Integer, default=0, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EmailThread(Base):
    __tablename__ = "email_threads"

    id = Column(String(64), primary_key=True, default=new_id)
    external_thread_id = Column(String(128), unique=True, nullable=False)
    recipient_email = Column(String(256), nullable=False)
    subject = Column(String(512), nullable=False)
    classification = Column(String(64), default="outbound", nullable=False)
    # outbound, recruiter_interest, interview_invite, rejection, bounce, opt_out, auto_reply
    bounced = Column(Boolean, default=False, nullable=False)
    opt_out_requested = Column(Boolean, default=False, nullable=False)
    follow_up_cancelled = Column(Boolean, default=False, nullable=False)
    delivery_status = Column(String(32), default="sent", nullable=False)  # queued, sent, delivered, bounced, failed
    last_message_snippet = Column(Text, default="", nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(String(64), primary_key=True, default=new_id)
    event_type = Column(String(64), nullable=False)
    severity = Column(String(16), default="info", nullable=False)  # info, warning, critical
    title = Column(String(256), nullable=False)
    message = Column(Text, nullable=False)
    read = Column(Boolean, default=False, nullable=False)
    metadata_json = Column(JSON, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    event_type = Column(String(64), primary_key=True)
    enabled = Column(Boolean, default=True, nullable=False)
    channel = Column(String(32), default="in_app", nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(String(64), primary_key=True, default=new_id)
    actor = Column(String(128), nullable=False)
    action = Column(String(128), nullable=False)
    resource_type = Column(String(64), nullable=False)
    resource_id = Column(String(128), nullable=True)
    details_json = Column(JSON, default=dict, nullable=False)
    outcome = Column(String(32), default="success", nullable=False)  # success, blocked, failed
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class IncidentLog(Base):
    __tablename__ = "incident_logs"

    id = Column(String(64), primary_key=True, default=new_id)
    severity = Column(String(16), nullable=False)  # low, medium, high, critical
    component = Column(String(128), nullable=False)
    summary = Column(Text, nullable=False)
    status = Column(String(32), default="open", nullable=False)  # open, mitigating, resolved
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class RetentionPolicy(Base):
    __tablename__ = "retention_policies"

    id = Column(Integer, primary_key=True, default=1)
    personal_data_days = Column(Integer, default=90, nullable=False)
    audit_log_days = Column(Integer, default=365, nullable=False)
    backup_retention_days = Column(Integer, default=30, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CandidateProfile(Base):
    __tablename__ = "candidate_profiles"

    id = Column(String(64), primary_key=True, default="default-candidate")
    full_name = Column(String(256), default="Alex Morgan", nullable=False)
    email = Column(String(256), default="alex.morgan@example.com", nullable=False)
    phone = Column(String(64), default="+1-555-0199", nullable=False)
    location = Column(String(256), default="San Francisco, CA", nullable=False)
    work_authorization = Column(String(128), default="US Citizen", nullable=False)
    requires_sponsorship = Column(Boolean, default=False, nullable=False)
    min_salary_usd = Column(Float, default=140000.0, nullable=False)
    verified_facts_json = Column(JSON, default=dict, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
