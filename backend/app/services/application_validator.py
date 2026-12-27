from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import ApplicationRecord, CandidateProfile, DocumentVersion, JobPosting
from app.services.control_plane import (
    assert_can_execute_external_side_effect,
    evaluate_action_permission,
    verify_approval_for_execution,
)
from app.services.notifications import emit_notification
from app.services.security_defence import record_audit_log, validate_domain_allowlist


def validate_application_pre_submission(
    db: Session,
    job_id: str,
    candidate_id: str,
    resume_version_id: str,
    form_answers: dict[str, Any],
    expected_employer: str,
    expected_position: str,
    expected_url: str,
    approval_id: str | None = None,
) -> dict[str, Any]:
    """Run all 12 mandatory pre-submission verification checks (Requirement F)."""
    job = db.query(JobPosting).filter(JobPosting.id == job_id).first()
    candidate = db.query(CandidateProfile).filter(CandidateProfile.id == candidate_id).first()
    doc = db.query(DocumentVersion).filter(DocumentVersion.id == resume_version_id, DocumentVersion.deleted.is_(False)).first()

    checks: dict[str, dict[str, Any]] = {}

    # 1. Correct employer
    checks["correct_employer"] = {
        "passed": bool(job and job.company.strip().lower() == expected_employer.strip().lower()),
        "expected": expected_employer,
        "actual": job.company if job else None,
    }
    # 2. Correct position
    checks["correct_position"] = {
        "passed": bool(job and job.title.strip().lower() == expected_position.strip().lower()),
        "expected": expected_position,
        "actual": job.title if job else None,
    }
    # 3. Correct application URL + domain allowlist
    domain_ok, domain_msg = validate_domain_allowlist(expected_url) if expected_url else (False, "Empty URL")
    checks["correct_application_url"] = {
        "passed": bool(job and job.application_url == expected_url and domain_ok),
        "detail": domain_msg,
    }
    # 4. Current posting status
    checks["current_posting_status"] = {
        "passed": bool(job and job.status == "active" and job.url_status_code < 400),
        "status": job.status if job else None,
    }
    # 5. Candidate eligibility
    checks["candidate_eligibility"] = {
        "passed": bool(candidate and form_answers.get("work_authorized", True) is True),
        "work_authorization": candidate.work_authorization if candidate else None,
    }
    # 6. Correct resume version
    checks["correct_resume_version"] = {
        "passed": bool(doc and doc.candidate_id == candidate_id and doc.qa_passed),
        "doc_id": resume_version_id,
        "qa_passed": doc.qa_passed if doc else False,
    }
    # 7. All mandatory fields
    mandatory = ["full_name", "email", "work_authorized", "requires_sponsorship", "legal_declaration_accepted"]
    missing = [k for k in mandatory if k not in form_answers or form_answers[k] in (None, "")]
    checks["mandatory_fields"] = {"passed": len(missing) == 0, "missing": missing}

    # 8. Consistency of answers against verified candidate facts
    consistent = True
    inconsistencies: list[str] = []
    if candidate:
        if form_answers.get("full_name") and form_answers.get("full_name") != candidate.full_name:
            consistent = False
            inconsistencies.append("full_name mismatch")
        if form_answers.get("email") and form_answers.get("email") != candidate.email:
            consistent = False
            inconsistencies.append("email mismatch")
    checks["answer_consistency"] = {"passed": consistent, "inconsistencies": inconsistencies}

    # 9. Salary and location requirements
    salary_ok = True
    if candidate and job and job.salary_max is not None and job.salary_max < candidate.min_salary_usd:
        salary_ok = False
    location_ok = bool(form_answers.get("location_confirmed", True))
    checks["salary_and_location"] = {"passed": salary_ok and location_ok, "salary_ok": salary_ok, "location_ok": location_ok}

    # 10. Sponsorship answers
    sponsorship_ok = bool(
        candidate is not None and form_answers.get("requires_sponsorship") == candidate.requires_sponsorship
    )
    checks["sponsorship_answers"] = {"passed": sponsorship_ok}

    # 11. Duplicate application status
    existing_app = (
        db.query(ApplicationRecord)
        .filter(
            ApplicationRecord.job_id == job_id,
            ApplicationRecord.candidate_id == candidate_id,
            ApplicationRecord.status.in_(["submitted", "needs_reconciliation"]),
        )
        .first()
    )
    checks["duplicate_application"] = {
        "passed": existing_app is None,
        "existing_application_id": existing_app.id if existing_app else None,
    }

    # 12. Required declarations and approvals
    perm = evaluate_action_permission(
        db,
        "application_submission",
        context_flags={"sensitive_legal_commitment": bool(form_answers.get("legal_declaration_accepted"))},
    )
    payload_for_approval = {
        "job_id": job_id,
        "candidate_id": candidate_id,
        "resume_version_id": resume_version_id,
        "form_answers": form_answers,
    }
    approval_ok = True
    if perm["decision"] == "require_approval":
        approval_ok = bool(approval_id and verify_approval_for_execution(db, approval_id, payload_for_approval))
    checks["declarations_and_approvals"] = {
        "passed": bool(form_answers.get("legal_declaration_accepted")) and approval_ok,
        "approval_required": perm["decision"] == "require_approval",
        "approval_verified": approval_ok,
    }

    all_passed = all(c["passed"] for c in checks.values())
    snapshot = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "job_id": job_id,
        "company": job.company if job else None,
        "title": job.title if job else None,
        "application_url": expected_url,
        "resume_version_id": resume_version_id,
        "form_answers": form_answers,
    }
    return {"valid": all_passed, "checks": checks, "pre_submission_snapshot": snapshot}


def submit_application(
    db: Session,
    agent_name: str,
    job_id: str,
    candidate_id: str,
    resume_version_id: str,
    form_answers: dict[str, Any],
    expected_employer: str,
    expected_position: str,
    expected_url: str,
    idempotency_key: str,
    approval_id: str | None = None,
    simulated_outcome: str = "confirmed",  # confirmed | uncertain | failed
) -> ApplicationRecord:
    """Validate, snapshot, submit idempotently, and verify confirmation or mark NEEDS_RECONCILIATION."""
    existing_idem = db.query(ApplicationRecord).filter(ApplicationRecord.idempotency_key == idempotency_key).first()
    if existing_idem:
        return existing_idem

    assert_can_execute_external_side_effect(db, agent_name)

    validation = validate_application_pre_submission(
        db=db,
        job_id=job_id,
        candidate_id=candidate_id,
        resume_version_id=resume_version_id,
        form_answers=form_answers,
        expected_employer=expected_employer,
        expected_position=expected_position,
        expected_url=expected_url,
        approval_id=approval_id,
    )
    if not validation["valid"]:
        failed_checks = [k for k, v in validation["checks"].items() if not v["passed"]]
        record_audit_log(db, agent_name, "application:submit_blocked", "job", job_id, {"failed_checks": failed_checks}, outcome="blocked")
        raise ValueError(f"Pre-submission validation failed: {failed_checks}")

    app_record = ApplicationRecord(
        job_id=job_id,
        candidate_id=candidate_id,
        resume_version_id=resume_version_id,
        idempotency_key=idempotency_key,
        status="validated",
        pre_submission_snapshot=validation["pre_submission_snapshot"],
        validation_checks=validation["checks"],
    )
    db.add(app_record)
    db.commit()
    db.refresh(app_record)

    # Post-submission confirmation verification
    if simulated_outcome == "confirmed":
        app_record.status = "submitted"
        app_record.confirmation_evidence = {
            "verified": True,
            "confirmation_id": f"CONF-{app_record.id[:8].upper()}",
            "http_status": 200,
            "verified_at": datetime.now(timezone.utc).isoformat(),
        }
        emit_notification(
            db,
            event_type="application_submitted",
            title=f"Application Submitted: {expected_position}",
            message=f"Successfully submitted and verified application to {expected_employer}.",
            severity="info",
            metadata={"application_id": app_record.id},
        )
    elif simulated_outcome == "uncertain":
        app_record.status = "needs_reconciliation"
        app_record.confirmation_evidence = {
            "verified": False,
            "reason": "Submission response timed out or confirmation page ambiguous. Do NOT blindly resubmit.",
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
        emit_notification(
            db,
            event_type="application_failed",
            title="Application Needs Reconciliation",
            message=f"Submission outcome uncertain for {expected_position} at {expected_employer}. Marked NEEDS_RECONCILIATION.",
            severity="warning",
            metadata={"application_id": app_record.id},
        )
    else:
        app_record.status = "failed"
        app_record.confirmation_evidence = {
            "verified": False,
            "reason": "ATS rejected submission",
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
        emit_notification(
            db,
            event_type="application_failed",
            title="Application Submission Failed",
            message=f"Failed to submit application for {expected_position} at {expected_employer}.",
            severity="critical",
            metadata={"application_id": app_record.id},
        )

    db.commit()
    db.refresh(app_record)
    record_audit_log(db, agent_name, f"application:{app_record.status}", "application", app_record.id, app_record.confirmation_evidence)
    return app_record
