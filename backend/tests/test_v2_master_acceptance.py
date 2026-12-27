from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest

from app.services import (
    auth_service,
    candidate_facts,
    control_plane,
    document_qa,
    interview_and_compliance,
    job_quality,
    matching_and_eligibility,
)


def test_01_candidate_facts_cannot_be_fabricated(db_session):
    u = auth_service.register_user(db_session, "factuser@example.com", "StrongPass123!")
    with pytest.raises(PermissionError, match="AI suggestions cannot be automatically marked as verified"):
        candidate_facts.add_candidate_fact(
            db_session, u["user_id"], "cand-1", "experience", "years", 10, source="ai_suggestion", verification_status="verified"
        )
    f = candidate_facts.add_candidate_fact(
        db_session, u["user_id"], "cand-1", "skill", "python", "Python 3.12", source="user_input", verification_status="user_unverified"
    )
    with pytest.raises(PermissionError, match="AI agents cannot promote"):
        candidate_facts.update_candidate_fact(db_session, u["user_id"], f.id, "Python 3.12", "verified", changed_by="ai_agent")


def test_02_03_04_matching_80_threshold_eligibility_and_sponsorship(db_session):
    job = job_quality.analyze_and_store_job(
        db_session,
        title="Senior Python Engineer",
        company="Acme Cloud",
        company_website="https://acme.example.com",
        application_url="https://boards.greenhouse.io/acme/jobs/501",
        description="Python FastAPI PostgreSQL",
    )

    # Scenario 2: Below 80% -> review, not apply
    low = matching_and_eligibility.evaluate_job_match_and_eligibility(
        db_session, job.id, ["html"], ["python", "fastapi", "postgresql", "kubernetes"], 1, 5, target_country_code="IN"
    )
    assert low.total_score < 80.0
    assert low.recommendation == "review"

    # Scenario 3 & 4: India requires no sponsorship; US requires sponsorship if employer doesn't sponsor -> ineligible even with 100% skills
    india_ok = matching_and_eligibility.evaluate_job_match_and_eligibility(
        db_session, job.id, ["python", "fastapi"], ["python", "fastapi"], 6, 5, target_country_code="IN", employer_offers_sponsorship=False
    )
    assert india_ok.total_score >= 80.0 and india_ok.eligible is True and india_ok.recommendation == "apply"

    us_blocked = matching_and_eligibility.evaluate_job_match_and_eligibility(
        db_session, job.id, ["python", "fastapi"], ["python", "fastapi"], 6, 5, target_country_code="US", employer_offers_sponsorship=False
    )
    assert us_blocked.total_score >= 80.0 and us_blocked.eligible is False and us_blocked.recommendation == "reject"

    # Conflict zone country risk blocks eligibility
    now = datetime.now(timezone.utc)
    matching_and_eligibility.record_country_risk_snapshot(
        db_session, "XX", "Conflict Country", "conflict_zone", "https://gov.example.org/advisory", now, now
    )
    conflict_blocked = matching_and_eligibility.evaluate_job_match_and_eligibility(
        db_session, job.id, ["python", "fastapi"], ["python", "fastapi"], 6, 5, target_country_code="XX", verified_authorizations=["XX"]
    )
    assert conflict_blocked.eligible is False


def test_07_12_16_captcha_tenant_isolation_and_invalid_docs(db_session):
    # Scenario 7: CAPTCHA / security challenge always requires human intervention
    control_plane.set_permission_mode(db_session, "autonomous")
    res = control_plane.evaluate_action_permission(db_session, "application_submission", {"security_challenge": True})
    assert res["decision"] == "require_approval"

    # Scenario 12: Multi-tenant isolation — User B cannot modify User A's fact
    u1 = auth_service.register_user(db_session, "tenantA@example.com", "StrongPass123!")
    u2 = auth_service.register_user(db_session, "tenantB@example.com", "StrongPass123!")
    f = candidate_facts.add_candidate_fact(db_session, u1["user_id"], "c1", "skill", "java", "Java 21", "user_input")
    with pytest.raises(PermissionError, match="access denied"):
        candidate_facts.update_candidate_fact(db_session, u2["user_id"], f.id, "Tampered", "verified", changed_by="user")

    # Logout all devices revokes active JWT sessions
    login = auth_service.login_user(db_session, "tenantA@example.com", "StrongPass123!")
    assert auth_service.authenticate_token(db_session, login["access_token"]).id == u1["user_id"]
    auth_service.logout_all_devices(db_session, u1["user_id"])
    with pytest.raises(PermissionError, match="revoked"):
        auth_service.authenticate_token(db_session, login["access_token"])

    # Scenario 16: Invalid/missing document fails QA
    qa = document_qa.validate_document_file("/tmp/nonexistent_resume_12345.pdf", "pdf", "Alex", "a@b.com", ["Summary"])
    assert qa["passed"] is False


def test_17_specialized_agents_and_compliance_registry(db_session):
    from app.services import agents_registry

    assert len(agents_registry.SPECIALIZED_AGENTS) == 17
    out = agents_registry.execute_typed_agent_step(
        db_session, agents_registry.AgentExecutionInput(agent_name="job_matching_agent", tool_name="score_job", payload={"job_id": "1"})
    )
    assert out.accepted is True

    # Compliance registry suspends unpermitted sources
    interview_and_compliance.register_job_source(
        db_session, "blocked-board", "browser_compliant", "https://blocked.example.com/tos", automation_permitted=False
    )
    with pytest.raises(PermissionError, match="suspended"):
        interview_and_compliance.assert_source_permitted(db_session, "blocked-board")

    # Duplicate calendar event prevention
    u = auth_service.register_user(db_session, "cal@example.com", "StrongPass123!")
    now = datetime.now(timezone.utc)
    interview_and_compliance.schedule_interview_round(db_session, u["user_id"], "app-1", 1, "Technical", now, "cal-uid-999")
    with pytest.raises(ValueError, match="Duplicate calendar event"):
        interview_and_compliance.schedule_interview_round(db_session, u["user_id"], "app-1", 1, "Technical", now, "cal-uid-999")
