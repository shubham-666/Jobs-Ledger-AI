from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.v2_entities import CountryRiskSnapshot, InterviewRecord, JobSourceRegistry, UserAccount
from app.services import (
    agents_registry,
    auth_service,
    candidate_facts,
    interview_and_compliance,
    matching_and_eligibility,
)

v1_router = APIRouter(prefix="/api/v1")


def get_current_user(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> UserAccount:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        return auth_service.authenticate_token(db, token)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))


class RegisterInput(BaseModel):
    email: str
    password: str


class LoginInput(BaseModel):
    email: str
    password: str


class FactInput(BaseModel):
    candidate_id: str = "default-candidate"
    category: str
    fact_key: str
    value: Any
    source: str
    verification_status: str = "user_unverified"


class MatchInput(BaseModel):
    job_id: str
    candidate_skills: list[str]
    required_skills: list[str]
    candidate_years_exp: float
    required_years_exp: float
    target_country_code: str = "IN"
    verified_authorizations: list[str] = []
    excluded_employers: list[str] = []
    min_threshold: float = 80.0
    employer_offers_sponsorship: bool = True


class CountryRiskInput(BaseModel):
    country_code: str
    country_name: str
    risk_level: str
    source_url: str
    published_at: datetime
    effective_date: datetime
    excluded_by_policy: bool = False


class InterviewCreateInput(BaseModel):
    application_id: str
    round_num: int = 1
    stage_name: str
    scheduled_at: datetime
    calendar_event_uid: str
    meeting_link: str | None = None


class SourceInput(BaseModel):
    source_name: str
    integration_type: str
    tos_url: str
    automation_permitted: bool = True


# --- Auth & Multi-tenant ---
@v1_router.post("/auth/register")
def api_v1_register(body: RegisterInput, db: Session = Depends(get_db)):
    try:
        return auth_service.register_user(db, body.email, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@v1_router.post("/auth/verify-email")
def api_v1_verify_email(token: str, db: Session = Depends(get_db)):
    try:
        u = auth_service.verify_email(db, token)
        return {"user_id": u.id, "email_verified": u.email_verified}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@v1_router.post("/auth/login")
def api_v1_login(body: LoginInput, db: Session = Depends(get_db)):
    try:
        return auth_service.login_user(db, body.email, body.password)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))


@v1_router.post("/auth/logout-all")
def api_v1_logout_all(user: UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    count = auth_service.logout_all_devices(db, user.id)
    return {"revoked_sessions": count}


# --- Candidate Facts (Tenant-scoped) ---
@v1_router.post("/facts")
def api_v1_add_fact(body: FactInput, user: UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        f = candidate_facts.add_candidate_fact(
            db, user.id, body.candidate_id, body.category, body.fact_key, body.value, body.source, body.verification_status
        )
        return {"id": f.id, "fact_key": f.fact_key, "verification_status": f.verification_status}
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@v1_router.get("/facts")
def api_v1_list_facts(user: UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    facts = candidate_facts.list_candidate_facts(db, user.id)
    return [{"id": f.id, "fact_key": f.fact_key, "value": f.value_json, "status": f.verification_status, "source": f.source} for f in facts]


# --- Matching & Country Risk ---
@v1_router.post("/jobs/match")
def api_v1_match_job(body: MatchInput, db: Session = Depends(get_db)):
    try:
        ev = matching_and_eligibility.evaluate_job_match_and_eligibility(
            db,
            body.job_id,
            body.candidate_skills,
            body.required_skills,
            body.candidate_years_exp,
            body.required_years_exp,
            body.target_country_code,
            body.verified_authorizations,
            body.excluded_employers,
            body.min_threshold,
            employer_offers_sponsorship=body.employer_offers_sponsorship,
        )
        return {
            "id": ev.id,
            "total_score": ev.total_score,
            "min_threshold": ev.min_threshold,
            "eligible": ev.eligible,
            "eligibility_reasons": ev.eligibility_reasons,
            "recommendation": ev.recommendation,
            "breakdown": ev.breakdown_json,
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@v1_router.post("/country-risk")
def api_v1_add_country_risk(body: CountryRiskInput, db: Session = Depends(get_db)):
    snap = matching_and_eligibility.record_country_risk_snapshot(
        db, body.country_code, body.country_name, body.risk_level, body.source_url, body.published_at, body.effective_date, body.excluded_by_policy
    )
    return {"id": snap.id, "country_code": snap.country_code, "risk_level": snap.risk_level, "excluded_by_policy": snap.excluded_by_policy}


@v1_router.get("/country-risk")
def api_v1_list_country_risk(db: Session = Depends(get_db)):
    return [
        {"country_code": r.country_code, "country_name": r.country_name, "risk_level": r.risk_level, "excluded": r.excluded_by_policy}
        for r in db.query(CountryRiskSnapshot).all()
    ]


# --- 17 Specialized Agents ---
@v1_router.get("/agents/specialized")
def api_v1_list_specialized_agents():
    return agents_registry.SPECIALIZED_AGENTS


# --- Interviews & Compliance Registry ---
@v1_router.post("/interviews")
def api_v1_schedule_interview(body: InterviewCreateInput, user: UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        rec = interview_and_compliance.schedule_interview_round(
            db, user.id, body.application_id, body.round_num, body.stage_name, body.scheduled_at, body.calendar_event_uid, body.meeting_link
        )
        return {"id": rec.id, "stage_name": rec.stage_name, "outcome": rec.outcome}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@v1_router.get("/interviews")
def api_v1_list_interviews(user: UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(InterviewRecord).filter(InterviewRecord.user_id == user.id).all()
    return [{"id": r.id, "stage": r.stage_name, "outcome": r.outcome, "scheduled_at": r.scheduled_at.isoformat()} for r in rows]


@v1_router.post("/compliance/sources")
def api_v1_register_source(body: SourceInput, db: Session = Depends(get_db)):
    src = interview_and_compliance.register_job_source(db, body.source_name, body.integration_type, body.tos_url, automation_permitted=body.automation_permitted)
    return {"source_name": src.source_name, "automation_permitted": src.automation_permitted, "suspended": src.suspended}


@v1_router.get("/compliance/sources")
def api_v1_list_sources(db: Session = Depends(get_db)):
    return [
        {"source_name": s.source_name, "integration_type": s.integration_type, "automation_permitted": s.automation_permitted, "suspended": s.suspended}
        for s in db.query(JobSourceRegistry).all()
    ]
