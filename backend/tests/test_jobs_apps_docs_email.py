from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest

from app.services import (
    application_validator,
    control_plane,
    document_qa,
    email_intelligence,
    job_quality,
)


def test_job_quality_and_fraud_detection(db_session):
    # Clean job
    clean = job_quality.analyze_and_store_job(
        db_session,
        title="Staff Python Engineer",
        company="Acme Cloud",
        company_website="https://acme.example.com",
        application_url="https://boards.greenhouse.io/acme/jobs/101",
        description="Build reliable FastAPI microservices and distributed queues.",
        salary_min=150000,
        salary_max=190000,
    )
    assert clean.status == "active"
    assert clean.quality_score >= 0.9

    # Duplicate job detection
    dup = job_quality.analyze_and_store_job(
        db_session,
        title="Staff Python Engineer",
        company="Acme Cloud",
        company_website="https://acme.example.com",
        application_url="https://boards.greenhouse.io/acme/jobs/102",
        description="Build reliable FastAPI microservices and distributed queues.",
    )
    assert "duplicate_posting" in dup.fraud_flags

    # Scam + broken URL + expired + inconsistent salary
    scam = job_quality.analyze_and_store_job(
        db_session,
        title="Easy Remote Clerk",
        company="Unknown",
        application_url="https://sketchy-jobs.example.net/apply",
        description="Send your SSN immediately and pay registration fee via wire transfer.",
        salary_min=200000,
        salary_max=100000,
        expires_at=datetime.now(timezone.utc) - timedelta(days=2),
        url_status_code=404,
    )
    assert scam.status == "scam"
    assert scam.fraud_confidence >= 0.7
    assert len(scam.fraud_evidence) >= 4


def test_document_qa_pdf_and_docx_and_application_validation(db_session):
    control_plane.start_all_agents(db_session)
    control_plane.set_permission_mode(db_session, "supervised")

    pdf_doc = document_qa.generate_and_validate_document(
        db_session,
        "default-candidate",
        "resume",
        "pdf",
        {"Summary": "Experienced backend engineer specializing in Python and distributed systems."},
        is_original=True,
    )
    assert pdf_doc.qa_passed is True
    assert pdf_doc.is_original is True
    assert pdf_doc.qa_report["extraction_ok"] is True

    docx_doc = document_qa.generate_and_validate_document(
        db_session,
        "default-candidate",
        "cover_letter",
        "docx",
        {"Opening": "Excited to apply for the Staff Python Engineer role."},
    )
    assert docx_doc.qa_passed is True
    assert docx_doc.version_num == 1

    job = job_quality.analyze_and_store_job(
        db_session,
        title="Staff Python Engineer",
        company="Acme Cloud",
        company_website="https://acme.example.com",
        application_url="https://boards.greenhouse.io/acme/jobs/777",
        description="Build reliable backend services.",
        salary_min=150000,
        salary_max=185000,
    )

    answers = {
        "full_name": "Alex Morgan",
        "email": "alex.morgan@example.com",
        "work_authorized": True,
        "requires_sponsorship": False,
        "location_confirmed": True,
        "legal_declaration_accepted": True,
    }
    payload = {
        "job_id": job.id,
        "candidate_id": "default-candidate",
        "resume_version_id": pdf_doc.id,
        "form_answers": answers,
    }

    # Fails without approval
    with pytest.raises(ValueError, match="Pre-submission validation failed"):
        application_validator.submit_application(
            db_session,
            "application_agent",
            job.id,
            "default-candidate",
            pdf_doc.id,
            answers,
            "Acme Cloud",
            "Staff Python Engineer",
            "https://boards.greenhouse.io/acme/jobs/777",
            "idem-app-fail-1",
        )

    # Approve and submit with uncertain outcome -> NEEDS_RECONCILIATION
    req = control_plane.create_approval_request(
        db_session, "application_submission", "application_agent", job.id, payload, "Submit"
    )
    control_plane.decide_approval_request(db_session, req.id, True)

    app_rec = application_validator.submit_application(
        db_session,
        "application_agent",
        job.id,
        "default-candidate",
        pdf_doc.id,
        answers,
        "Acme Cloud",
        "Staff Python Engineer",
        "https://boards.greenhouse.io/acme/jobs/777",
        "idem-app-uncertain-1",
        approval_id=req.id,
        simulated_outcome="uncertain",
    )
    assert app_rec.status == "needs_reconciliation"
    assert app_rec.pre_submission_snapshot["resume_version_id"] == pdf_doc.id


def test_email_intelligence_classification_opt_out_and_quotas(db_session):
    email_intelligence.connect_gmail_oauth(db_session, "alex@gmail.com", "ref-1")
    thread = email_intelligence.send_tracked_email(
        db_session, "recruiter@acme.com", "Application Follow-up", "Hello!", thread_id="thr-100"
    )
    assert thread.delivery_status == "sent"

    # Interview invite cancels follow-up
    updated = email_intelligence.sync_reply_to_thread(
        db_session, "thr-100", "We would love to schedule an interview! Pick a slot on calendly.com/acme."
    )
    assert updated.classification == "interview_invite"
    assert updated.follow_up_cancelled is True

    # Opt-out blocks future sends to same recipient
    email_intelligence.send_tracked_email(
        db_session, "optout@acme.com", "Intro", "Hi!", thread_id="thr-opt"
    )
    email_intelligence.sync_reply_to_thread(db_session, "thr-opt", "Please unsubscribe me and do not contact again.")
    with pytest.raises(PermissionError, match="opted out"):
        email_intelligence.send_tracked_email(db_session, "optout@acme.com", "Follow-up", "Checking in")
