from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import (
    ApplicationRecord,
    AuditLog,
    CandidateProfile,
    DocumentVersion,
    EmailIntegration,
    EmailThread,
    Notification,
    RetentionPolicy,
)
from app.services.email_intelligence import revoke_gmail_oauth
from app.services.security_defence import record_audit_log


def get_or_create_retention_policy(db: Session) -> RetentionPolicy:
    policy = db.query(RetentionPolicy).filter(RetentionPolicy.id == 1).first()
    if not policy:
        settings = get_settings()
        policy = RetentionPolicy(
            id=1,
            personal_data_days=settings.default_retention_days,
            audit_log_days=365,
            backup_retention_days=settings.backup_retention_days,
        )
        db.add(policy)
        db.commit()
        db.refresh(policy)
    return policy


def update_retention_policy(
    db: Session,
    personal_data_days: int | None = None,
    audit_log_days: int | None = None,
    backup_retention_days: int | None = None,
) -> RetentionPolicy:
    policy = get_or_create_retention_policy(db)
    if personal_data_days is not None:
        policy.personal_data_days = personal_data_days
    if audit_log_days is not None:
        policy.audit_log_days = audit_log_days
    if backup_retention_days is not None:
        policy.backup_retention_days = backup_retention_days
    db.commit()
    db.refresh(policy)
    record_audit_log(
        db,
        "user",
        "privacy:update_retention",
        "retention_policy",
        "1",
        {
            "personal_data_days": policy.personal_data_days,
            "audit_log_days": policy.audit_log_days,
            "backup_retention_days": policy.backup_retention_days,
        },
    )
    return policy


def export_personal_data(db: Session, candidate_id: str = "default-candidate") -> dict[str, Any]:
    """Export all candidate personal data, applications, documents, email threads, and security activity."""
    candidate = db.query(CandidateProfile).filter(CandidateProfile.id == candidate_id).first()
    docs = db.query(DocumentVersion).filter(DocumentVersion.candidate_id == candidate_id, DocumentVersion.deleted.is_(False)).all()
    apps = db.query(ApplicationRecord).filter(ApplicationRecord.candidate_id == candidate_id).all()
    threads = db.query(EmailThread).all()
    audits = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(200).all()

    record_audit_log(db, "user", "privacy:export_data", "candidate", candidate_id)
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "candidate": {
            "id": candidate.id,
            "full_name": candidate.full_name,
            "email": candidate.email,
            "phone": candidate.phone,
            "location": candidate.location,
            "work_authorization": candidate.work_authorization,
        }
        if candidate
        else None,
        "documents": [
            {"id": d.id, "doc_type": d.doc_type, "version": d.version_num, "format": d.format, "is_original": d.is_original}
            for d in docs
        ],
        "applications": [{"id": a.id, "job_id": a.job_id, "status": a.status, "resume_version_id": a.resume_version_id} for a in apps],
        "email_threads": [{"id": t.external_thread_id, "recipient": t.recipient_email, "subject": t.subject, "classification": t.classification} for t in threads],
        "recent_security_activity": [{"action": a.action, "outcome": a.outcome, "at": a.created_at.isoformat()} for a in audits],
    }


def delete_uploaded_resumes(db: Session, candidate_id: str = "default-candidate") -> dict[str, Any]:
    docs = db.query(DocumentVersion).filter(DocumentVersion.candidate_id == candidate_id, DocumentVersion.deleted.is_(False)).all()
    deleted_count = 0
    for d in docs:
        p = Path(d.file_path)
        if p.exists():
            p.unlink()
        d.deleted = True
        deleted_count += 1
    db.commit()
    record_audit_log(db, "user", "privacy:delete_resumes", "document", candidate_id, {"deleted_count": deleted_count})
    return {"deleted_resumes": deleted_count}


def revoke_all_external_integrations(db: Session) -> dict[str, Any]:
    revoke_gmail_oauth(db)
    integ = db.query(EmailIntegration).filter(EmailIntegration.id == 1).first()
    if integ:
        integ.token_ref = None
        integ.account_email = None
        integ.oauth_connected = False
    db.commit()
    record_audit_log(db, "user", "privacy:revoke_integrations", "integrations", "all")
    return {"gmail_revoked": True, "tokens_deleted": True}


def apply_retention_policies(db: Session, backup_dir: str | None = None) -> dict[str, Any]:
    """Enforce retention periods on derived data, notifications, and backup files."""
    policy = get_or_create_retention_policy(db)
    now = datetime.now(timezone.utc)
    personal_cutoff = now - timedelta(days=policy.personal_data_days)
    backup_cutoff = now - timedelta(days=policy.backup_retention_days)

    purged_notifications = db.query(Notification).filter(Notification.created_at < personal_cutoff).delete()
    purged_backups = 0
    bdir = Path(backup_dir or get_settings().backup_dir)
    if bdir.exists():
        for f in bdir.iterdir():
            if f.is_file():
                mtime = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc)
                if mtime < backup_cutoff:
                    f.unlink()
                    purged_backups += 1
    db.commit()
    record_audit_log(
        db,
        "system",
        "privacy:apply_retention",
        "retention_policy",
        "1",
        {"purged_notifications": purged_notifications, "purged_backups": purged_backups},
    )
    return {"purged_notifications": purged_notifications, "purged_backups": purged_backups}


def delete_account_and_data(db: Session, candidate_id: str = "default-candidate") -> dict[str, Any]:
    """Delete candidate account, uploaded resumes, derived application/email data, and revoke stored tokens."""
    res_docs = delete_uploaded_resumes(db, candidate_id)
    revoke_all_external_integrations(db)
    apps_deleted = db.query(ApplicationRecord).filter(ApplicationRecord.candidate_id == candidate_id).delete()
    threads_deleted = db.query(EmailThread).delete()
    cand_deleted = db.query(CandidateProfile).filter(CandidateProfile.id == candidate_id).delete()
    db.commit()
    record_audit_log(
        db,
        "user",
        "privacy:delete_account",
        "candidate",
        candidate_id,
        {"apps_deleted": apps_deleted, "threads_deleted": threads_deleted, "resumes": res_docs["deleted_resumes"]},
    )
    return {
        "account_deleted": cand_deleted > 0,
        "resumes_deleted": res_docs["deleted_resumes"],
        "applications_deleted": apps_deleted,
        "email_threads_deleted": threads_deleted,
        "tokens_revoked": True,
    }


def get_security_activity(db: Session, limit: int = 100) -> list[dict[str, Any]]:
    logs = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit).all()
    return [
        {
            "id": l.id,
            "actor": l.actor,
            "action": l.action,
            "resource_type": l.resource_type,
            "resource_id": l.resource_id,
            "outcome": l.outcome,
            "details": l.details_json,
            "created_at": l.created_at.isoformat(),
        }
        for l in logs
    ]
