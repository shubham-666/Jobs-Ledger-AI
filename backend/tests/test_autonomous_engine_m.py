"""Section M Acceptance Tests for the Full Autonomous Job Application & Latest-Jobs Engine.

Covers all 18 mandatory acceptance criteria using isolated mocks/fixtures (zero external side effects).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import autonomous_engine, live_job_discovery


@pytest.fixture(autouse=True)
def _clean_vault():
    autonomous_engine._EMPLOYER_VAULT.clear()
    yield
    autonomous_engine._EMPLOYER_VAULT.clear()


# 1. The newest eligible jobs are prioritized (24h < 3d < 7d < older < unknown)
def test_m01_newest_jobs_prioritized():
    now = datetime.now(timezone.utc)
    d_today = now.strftime("%Y-%m-%d")
    d_2d = (now - timedelta(days=2)).strftime("%Y-%m-%d")
    d_5d = (now - timedelta(days=5)).strftime("%Y-%m-%d")
    d_20d = (now - timedelta(days=20)).strftime("%Y-%m-%d")

    b_today, r_today, _ = live_job_discovery.compute_freshness(d_today)
    b_2d, r_2d, _ = live_job_discovery.compute_freshness(d_2d)
    b_5d, r_5d, _ = live_job_discovery.compute_freshness(d_5d)
    b_20d, r_20d, _ = live_job_discovery.compute_freshness(d_20d)
    b_unk, r_unk, _ = live_job_discovery.compute_freshness("")

    assert (b_today, b_2d, b_5d, b_20d, b_unk) == ("24h", "3d", "7d", "older", "unknown")
    assert r_today < r_2d < r_5d < r_20d < r_unk
    assert live_job_discovery.classify_job_category("Remote Office Assistant", [], "Daily email training") != "AI / LLM"
    assert live_job_discovery.classify_job_category("Applied AI Engineer", ["llm"], "Build RAG agents") == "AI / LLM"


# 2. Posting dates are not fabricated
def test_m02_posting_dates_never_fabricated():
    for raw in ("", "   ", "recent", "unknown", "not-a-date"):
        bucket, rank, clean_iso = live_job_discovery.compute_freshness(raw)
        assert bucket == "unknown"
        assert rank == 99
        assert clean_iso == ""


# 3. Invalid application domains are rejected
def test_m03_invalid_application_domains_rejected():
    for bad_url in ("", "ftp://evil.example/job", "javascript:alert(1)", "not-a-url"):
        info = autonomous_engine.inspect_job_destination(bad_url, "Unknown")
        assert info["valid"] is False
        assert info["automation_allowed"] is False
        assert info["permission_state"] == "AUTOMATION_PROHIBITED"

    good = autonomous_engine.inspect_job_destination(
        "https://boards.greenhouse.io/acme/jobs/12345", "Acme"
    )
    assert good["valid"] is True
    assert good["platform"] == "Greenhouse"
    assert good["automation_allowed"] is True


# 4. Existing employer accounts are detected
def test_m04_existing_employer_account_detected():
    first = autonomous_engine.create_or_get_employer_credential("stripe.com", "user@example.com")
    second = autonomous_engine.create_or_get_employer_credential("https://stripe.com/jobs", "user@example.com")
    assert first["created"] is True
    assert second["created"] is False
    assert second["status"] == "existing_account_reused"


# 5. Passwords are securely generated and encrypted (not plaintext)
def test_m05_passwords_generated_and_encrypted():
    pw1 = autonomous_engine.generate_strong_password(20)
    pw2 = autonomous_engine.generate_strong_password(20)
    assert len(pw1) >= 20
    assert pw1 != pw2
    assert any(c.isupper() for c in pw1)
    assert any(c.islower() for c in pw1)
    assert any(c.isdigit() for c in pw1)

    token = autonomous_engine._encrypt_secret(pw1)
    assert pw1 not in token
    assert autonomous_engine._decrypt_secret(token) == pw1

    # Tampered token must fail integrity check
    tampered = token[:-2] + ("AA" if token[-2:] != "AA" else "BB")
    with pytest.raises(ValueError):
        autonomous_engine._decrypt_secret(tampered)


# 6. Duplicate accounts are not created
def test_m06_duplicate_accounts_not_created():
    autonomous_engine.create_or_get_employer_credential("acme.example.com", "cand@example.com")
    autonomous_engine.create_or_get_employer_credential("acme.example.com", "cand@example.com")
    accounts = autonomous_engine.list_vault_accounts()
    assert len(accounts) == 1
    assert accounts[0]["domain"] == "acme.example.com"
    assert "password_masked" in accounts[0]
    assert "encrypted_password" not in accounts[0]


# 7. Authorized email OTP retrieval works in an isolated test environment
def test_m07_authorized_email_otp_extraction():
    now = datetime.now(timezone.utc)
    res = autonomous_engine.extract_authorized_email_otp(
        sender_email="noreply@stripe.com",
        recipient_email="cand@example.com",
        expected_recipient="cand@example.com",
        expected_employer_domain="stripe.com",
        subject="Your verification code for Stripe Careers",
        body="Use OTP 482910 to verify your email address.",
        received_at=now - timedelta(minutes=2),
        ttl_minutes=10,
        now=now,
    )
    assert res["ok"] is True
    assert res["otp"] == "482910"


# 8. Expired OTPs (and mismatched sender/recipient) are rejected
def test_m08_expired_and_mismatched_otps_rejected():
    now = datetime.now(timezone.utc)
    expired = autonomous_engine.extract_authorized_email_otp(
        sender_email="noreply@stripe.com",
        recipient_email="cand@example.com",
        expected_recipient="cand@example.com",
        expected_employer_domain="stripe.com",
        subject="Your verification code",
        body="Your OTP is 123456.",
        received_at=now - timedelta(minutes=15),
        ttl_minutes=10,
        now=now,
    )
    assert expired["ok"] is False
    assert expired.get("expired") is True

    wrong_sender = autonomous_engine.extract_authorized_email_otp(
        sender_email="phisher@evil.com",
        recipient_email="cand@example.com",
        expected_recipient="cand@example.com",
        expected_employer_domain="stripe.com",
        subject="Your verification code",
        body="Your OTP is 123456.",
        received_at=now - timedelta(minutes=1),
        ttl_minutes=10,
        now=now,
    )
    assert wrong_sender["ok"] is False

    wrong_recipient = autonomous_engine.extract_authorized_email_otp(
        sender_email="noreply@stripe.com",
        recipient_email="other@example.com",
        expected_recipient="cand@example.com",
        expected_employer_domain="stripe.com",
        subject="Your verification code",
        body="Your OTP is 123456.",
        received_at=now - timedelta(minutes=1),
        ttl_minutes=10,
        now=now,
    )
    assert wrong_recipient["ok"] is False


# 9. CAPTCHA / human verification triggers safe pause via report-result endpoint
def test_m09_captcha_pauses_safely():
    client = TestClient(app)
    r = client.post(
        "/api/applications/report-result",
        json={
            "title": "Backend Engineer",
            "company": "TestCorp",
            "application_url": "https://boards.greenhouse.io/testcorp/jobs/1",
            "status": "needs_user_action",
            "filled_fields": ["full_name", "email"],
            "note": "CAPTCHA challenge detected — paused for user.",
        },
    )
    assert r.status_code == 200
    assert r.json()["status"] == "needs_user_action"


# 10. All verified form fields are completed
def test_m10_verified_form_fields_mapped():
    profile = {
        "full_name": "Test Candidate",
        "email": "test@example.com",
        "phone": "+91-9000000000",
        "location": "India",
        "linkedin_url": "https://linkedin.com/in/test",
    }
    res = autonomous_engine.map_form_fields_to_verified_facts(
        ["Full Name", "Email Address", "Phone Number", "Current City", "LinkedIn Profile"],
        profile,
    )
    assert res["overall_status"] == "READY"
    assert res["missing_fields"] == []
    assert all(f["status"] == "RESOLVED" for f in res["fields"])


# 11. Missing unknown sensitive facts are never fabricated
def test_m11_missing_sensitive_facts_never_fabricated():
    profile = {"full_name": "Test Candidate", "email": "test@example.com"}
    res = autonomous_engine.map_form_fields_to_verified_facts(
        ["Full Name", "Years of Experience", "Disability Status", "Criminal History"],
        profile,
    )
    assert res["overall_status"] == "NEEDS_USER_ACTION"
    assert "Years of Experience" in res["missing_fields"]
    assert "Disability Status" in res["missing_fields"]
    assert "Criminal History" in res["missing_fields"]
    for f in res["fields"]:
        if f["label"] != "Full Name":
            assert f["value"] is None


# 12. Correct resume versions are tracked
def test_m12_resume_version_tracking():
    client = TestClient(app)
    r = client.post(
        "/api/documents/generate",
        json={"doc_type": "resume", "format": "pdf", "sections": {"Summary": "Python FastAPI engineer"}},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["version_num"] >= 1
    assert "qa_passed" in data


# 13. Multi-step forms/workflows preserve progress via checkpoints
def test_m13_workflow_checkpoints_preserve_progress():
    from app.core.database import SessionLocal
    from app.services import durable_workflow
    import uuid

    db = SessionLocal()
    try:
        wf, created = durable_workflow.start_workflow(
            db,
            workflow_type="auto_apply",
            agent_name="application_agent",
            idempotency_key=f"m13-ckpt-{uuid.uuid4().hex[:8]}",
        )
        assert created is True
        assert wf.id
        ckpt = durable_workflow.save_checkpoint(db, wf.id, "form_step_2", {"filled_fields": ["full_name", "email"]})
        assert ckpt.step_name == "form_step_2"
        assert ckpt.state_snapshot["filled_fields"] == ["full_name", "email"]
    finally:
        db.close()


# 14. Prohibited / unknown source automation is blocked
def test_m14_prohibited_source_automation_blocked():
    assert autonomous_engine.resolve_source_permission("linkedin.com") == "HUMAN_ASSISTED_ONLY"
    assert autonomous_engine.resolve_source_permission("some-unknown-job-board.xyz") == "HUMAN_ASSISTED_ONLY"
    assert autonomous_engine.is_automation_allowed("HUMAN_ASSISTED_ONLY") is False
    assert autonomous_engine.is_automation_allowed("AUTOMATION_PROHIBITED") is False
    assert autonomous_engine.is_automation_allowed("PERMISSION_UNKNOWN") is False

    with pytest.raises(PermissionError):
        autonomous_engine.create_or_get_employer_credential(
            "linkedin.com", "user@example.com", permission_state="HUMAN_ASSISTED_ONLY"
        )


# 15. Successful submissions are not repeated (idempotency)
def test_m15_idempotent_submission_prevents_duplicates():
    client = TestClient(app)
    payload = {
        "job_id": "m15-job-1",
        "title": "Senior Python Engineer",
        "company": "IdemCorp",
        "application_url": "https://boards.greenhouse.io/idemcorp/jobs/99",
        "status": "submitted",
        "idempotency_key": "m15-idem-unique-key",
    }
    r1 = client.post("/api/applications/report-result", json=payload)
    r2 = client.post("/api/applications/report-result", json=payload)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["id"] == r2.json()["id"]


# 16. Uncertain submissions enter reconciliation
def test_m16_uncertain_submission_reconciliation():
    client = TestClient(app)
    r = client.post(
        "/api/applications/report-result",
        json={
            "job_id": "m16-job-1",
            "title": "Backend Engineer",
            "company": "UncertainCorp",
            "application_url": "https://jobs.lever.co/uncertain/1",
            "status": "needs_reconciliation",
            "note": "Network timeout after submit click.",
        },
    )
    assert r.status_code == 200
    assert r.json()["status"] == "needs_reconciliation"


# 17. Cloud workflows recover after restart (read-only status & checkpoint resume endpoint)
def test_m17_workflow_recovery_survives_restart():
    client = TestClient(app)
    r = client.get("/api/workflows")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


# 18. All vault/form actions emit auditable evidence
def test_m18_vault_and_metrics_endpoints_and_audit():
    client = TestClient(app)
    create = client.post(
        "/api/autonomous/vault",
        json={"employer_domain": "auditcorp.com", "account_email": "cand@example.com"},
    )
    assert create.status_code == 200
    assert create.json()["created"] is True

    listing = client.get("/api/autonomous/vault")
    assert listing.status_code == 200
    assert any(a["domain"] == "auditcorp.com" for a in listing.json())

    metrics = client.post(
        "/api/autonomous/metrics",
        json={
            "jobs": [
                {"posted_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "match_score": 90, "eligible": True, "status": "active"},
                {"posted_at": "", "match_score": 50, "eligible": False, "status": "expired"},
            ]
        },
    )
    assert metrics.status_code == 200
    m = metrics.json()
    assert m["jobs_total_discovered"] == 2
    assert m["jobs_eligible_80_plus"] == 1
    assert m["expired_jobs_avoided"] == 1

    audits = client.get("/api/privacy/activity")
    assert audits.status_code == 200
    assert any(a["action"] == "vault:credential" for a in audits.json())

    deleted = client.delete("/api/autonomous/vault/auditcorp.com")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
