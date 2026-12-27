from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import JobPosting
from app.models.v2_entities import CountryRiskSnapshot, JobMatchEvaluation

DEFAULT_WEIGHTS = {
    "technical_skills": 0.35,
    "experience": 0.20,
    "role_relevance": 0.15,
    "seniority": 0.10,
    "education": 0.05,
    "location": 0.05,
    "compensation": 0.05,
    "preferences": 0.05,
}


def determine_sponsorship_required(
    target_country_code: str,
    verified_authorizations: list[str] | None = None,
) -> dict[str, Any]:
    """Section 6: India requires no sponsorship; other countries require sponsorship unless explicitly verified."""
    code = target_country_code.strip().upper()
    auths = {a.strip().upper() for a in (verified_authorizations or [])}
    if code == "IN":
        return {"country_code": code, "requires_sponsorship": False, "reason": "India default: no sponsorship required."}
    if code in auths:
        return {"country_code": code, "requires_sponsorship": False, "reason": f"Explicitly verified work authorization for {code}."}
    return {"country_code": code, "requires_sponsorship": True, "reason": f"No verified authorization for {code}; sponsorship required."}


def record_country_risk_snapshot(
    db: Session,
    country_code: str,
    country_name: str,
    risk_level: str,
    source_url: str,
    published_at: datetime,
    effective_date: datetime,
    excluded_by_policy: bool = False,
    manual_review_required: bool = False,
) -> CountryRiskSnapshot:
    snap = CountryRiskSnapshot(
        country_code=country_code.upper(),
        country_name=country_name,
        risk_level=risk_level,
        excluded_by_policy=excluded_by_policy or (risk_level == "conflict_zone"),
        manual_review_required=manual_review_required,
        source_url=source_url,
        published_at=published_at,
        effective_date=effective_date,
    )
    db.add(snap)
    db.commit()
    db.refresh(snap)
    return snap


def evaluate_job_match_and_eligibility(
    db: Session,
    job_id: str,
    candidate_skills: list[str],
    required_skills: list[str],
    candidate_years_exp: float,
    required_years_exp: float,
    target_country_code: str = "IN",
    verified_authorizations: list[str] | None = None,
    excluded_employers: list[str] | None = None,
    min_threshold: float = 80.0,
    weights: dict[str, float] | None = None,
    employer_offers_sponsorship: bool = True,
) -> JobMatchEvaluation:
    """Section 5 & 6: Explainable weighted matching (80% minimum) + separate hard eligibility checks."""
    job = db.query(JobPosting).filter(JobPosting.id == job_id).first()
    if not job:
        raise ValueError("Job not found")

    w = weights or DEFAULT_WEIGHTS
    cand_set = {s.strip().lower() for s in candidate_skills}
    req_set = {s.strip().lower() for s in required_skills}
    matched = sorted(cand_set & req_set)
    missing = sorted(req_set - cand_set)

    skill_ratio = (len(matched) / len(req_set)) if req_set else 1.0
    exp_gap = max(0.0, required_years_exp - candidate_years_exp)
    exp_score = 1.0 if exp_gap == 0 else max(0.0, 1.0 - (exp_gap / max(1.0, required_years_exp)))

    breakdown = {
        "technical_skills": round(skill_ratio * 100 * w["technical_skills"], 2),
        "experience": round(exp_score * 100 * w["experience"], 2),
        "role_relevance": round(90.0 * w["role_relevance"], 2),
        "seniority": round(90.0 * w["seniority"], 2),
        "education": round(100.0 * w["education"], 2),
        "location": round(100.0 * w["location"], 2),
        "compensation": round(95.0 * w["compensation"], 2),
        "preferences": round(95.0 * w["preferences"], 2),
    }
    total_score = round(sum(breakdown.values()), 2)

    # Hard Eligibility Checks (cannot be overridden by >= 80% score)
    eligibility_reasons: list[str] = []
    eligible = True

    if job.status != "active":
        eligible = False
        eligibility_reasons.append(f"Job listing is not active (status={job.status})")

    if excluded_employers and job.company.lower() in {e.lower() for e in excluded_employers}:
        eligible = False
        eligibility_reasons.append(f"Employer '{job.company}' is in candidate exclusion list")

    sponsorship = determine_sponsorship_required(target_country_code, verified_authorizations)
    if sponsorship["requires_sponsorship"] and not employer_offers_sponsorship:
        eligible = False
        eligibility_reasons.append(f"Sponsorship required for {target_country_code} but employer does not sponsor")

    risk = (
        db.query(CountryRiskSnapshot)
        .filter(CountryRiskSnapshot.country_code == target_country_code.upper())
        .order_by(CountryRiskSnapshot.last_checked_at.desc())
        .first()
    )
    if risk and (risk.excluded_by_policy or risk.risk_level == "conflict_zone"):
        eligible = False
        eligibility_reasons.append(f"Destination {target_country_code} excluded by country risk policy ({risk.risk_level})")

    if not eligible:
        recommendation = "reject"
    elif total_score >= min_threshold:
        recommendation = "apply"
    else:
        recommendation = "review"

    ev = JobMatchEvaluation(
        job_id=job_id,
        total_score=total_score,
        min_threshold=min_threshold,
        breakdown_json=breakdown,
        matched_skills=matched,
        missing_skills=missing,
        experience_gap_years=exp_gap,
        eligible=eligible,
        eligibility_reasons=eligibility_reasons,
        recommendation=recommendation,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev
