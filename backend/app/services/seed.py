from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.entities import (
    AgentConfig,
    CandidateProfile,
    NotificationPreference,
    PermissionRule,
)
from app.services.control_plane import get_or_create_control_state
from app.services.cost_manager import get_or_create_budget_config
from app.services.email_intelligence import get_or_create_email_integration
from app.services.notifications import NOTIFICATION_EVENT_TYPES
from app.services.privacy_control import get_or_create_retention_policy

DEFAULT_AGENTS = [
    {
        "id": "agent-discovery",
        "name": "job_discovery_agent",
        "role": "Job Discovery & Fraud Screening",
        "allowed_tools": ["fetch_job_board", "analyze_job_quality"],
        "budget_limit_usd": 10.0,
    },
    {
        "id": "agent-resume",
        "name": "resume_tailoring_agent",
        "role": "Resume & Cover Letter QA",
        "allowed_tools": ["generate_document", "validate_document"],
        "budget_limit_usd": 15.0,
    },
    {
        "id": "agent-apply",
        "name": "application_agent",
        "role": "Form Completion & Submission",
        "allowed_tools": ["fill_application_form", "submit_application"],
        "budget_limit_usd": 20.0,
    },
    {
        "id": "agent-recruiter",
        "name": "recruiter_outreach_agent",
        "role": "Recruiter Discovery & Email Intelligence",
        "allowed_tools": ["discover_recruiters", "send_email", "sync_replies"],
        "budget_limit_usd": 10.0,
    },
]

DEFAULT_PERMISSION_MATRIX = [
    ("job_discovery", "require_approval", "auto", "auto", False, "Search and score job boards for matching roles"),
    ("resume_generation", "require_approval", "auto", "auto", False, "Generate tailored PDF/DOCX resume versions"),
    ("application_form_completion", "require_approval", "auto", "auto", False, "Pre-fill application form fields"),
    ("application_submission", "require_approval", "require_approval", "auto", False, "Submit finalized job application externally"),
    ("recruiter_discovery", "require_approval", "auto", "auto", False, "Identify hiring managers and recruiters"),
    ("email_sending", "require_approval", "require_approval", "auto", False, "Send outbound email via Gmail OAuth"),
    ("follow_ups", "require_approval", "require_approval", "auto", False, "Send scheduled follow-up messages"),
    ("legal_declarations", "require_approval", "require_approval", "require_approval", True, "Attestations, work authorization, and legal commitments"),
]


def seed_defaults(db: Session) -> None:
    get_or_create_control_state(db)
    get_or_create_budget_config(db)
    get_or_create_retention_policy(db)
    get_or_create_email_integration(db)

    if not db.query(CandidateProfile).filter(CandidateProfile.id == "default-candidate").first():
        db.add(
            CandidateProfile(
                id="default-candidate",
                full_name="Alex Morgan",
                email="alex.morgan@example.com",
                phone="+1-555-0199",
                location="San Francisco, CA",
                work_authorization="US Citizen",
                requires_sponsorship=False,
                min_salary_usd=140000.0,
                verified_facts_json={"years_experience": 6, "degree": "B.S. Computer Science"},
            )
        )

    for ag in DEFAULT_AGENTS:
        if not db.query(AgentConfig).filter(AgentConfig.id == ag["id"]).first():
            db.add(AgentConfig(**ag))

    for action_type, manual_p, sup_p, auto_p, always_hr, desc in DEFAULT_PERMISSION_MATRIX:
        if not db.query(PermissionRule).filter(PermissionRule.action_type == action_type).first():
            db.add(
                PermissionRule(
                    action_type=action_type,
                    manual_policy=manual_p,
                    supervised_policy=sup_p,
                    autonomous_policy=auto_p,
                    always_require_human_approval=always_hr,
                    description=desc,
                )
            )

    for ev in NOTIFICATION_EVENT_TYPES:
        if not db.query(NotificationPreference).filter(NotificationPreference.event_type == ev).first():
            db.add(NotificationPreference(event_type=ev, enabled=True, channel="in_app"))

    # Seed authorized public job sources (Section 4 & 27)
    from datetime import datetime, timezone
    from app.models.v2_entities import CountryRiskSnapshot, JobSourceRegistry

    default_sources = [
        ("Remotive", "official_api", "https://remotive.com/api/remote-jobs", "https://remotive.com/terms-of-service"),
        ("Arbeitnow", "official_api", "https://www.arbeitnow.com/api/job-board-api", "https://www.arbeitnow.com/terms"),
        ("Jobicy", "official_api", "https://jobicy.com/api/v2/remote-jobs", "https://jobicy.com/terms"),
        ("The Muse", "official_api", "https://www.themuse.com/api/public/jobs", "https://www.themuse.com/terms"),
        ("RemoteOK", "official_api", "https://remoteok.com/api", "https://remoteok.com/terms"),
    ]
    for name, itype, docs, tos in default_sources:
        if not db.query(JobSourceRegistry).filter(JobSourceRegistry.source_name == name).first():
            db.add(JobSourceRegistry(
                source_name=name, integration_type=itype, api_docs_url=docs,
                tos_url=tos, automation_permitted=True, suspended=False,
            ))

    # Seed baseline country risk snapshots (Section 6)
    now = datetime.now(timezone.utc)
    if db.query(CountryRiskSnapshot).count() == 0:
        for code, cname, risk, excl in [
            ("IN", "India", "low", False),
            ("US", "United States", "low", False),
            ("GB", "United Kingdom", "low", False),
            ("DE", "Germany", "low", False),
        ]:
            db.add(CountryRiskSnapshot(
                country_code=code, country_name=cname, risk_level=risk,
                excluded_by_policy=excl, manual_review_required=False,
                source_url="https://travel.state.gov/content/travel/en/traveladvisories/traveladvisories.html",
                published_at=now, effective_date=now,
            ))

    db.commit()
