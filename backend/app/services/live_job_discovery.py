from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus

import httpx
from sqlalchemy.orm import Session

from app.models.entities import CandidateProfile
from app.services import job_quality, matching_and_eligibility, notifications


def build_linkedin_search_links(roles: list[str], locations: list[str]) -> list[dict[str, str]]:
    """Generate compliant LinkedIn job search URLs without bypassing login/anti-bot controls."""
    links: list[dict[str, str]] = []
    for role in roles[:4]:
        for loc in locations[:2]:
            q = quote_plus(role)
            l = quote_plus(loc)
            links.append(
                {
                    "source": "LinkedIn",
                    "role": role,
                    "location": loc,
                    "url": f"https://www.linkedin.com/jobs/search/?keywords={q}&location={l}&f_TPR=r604800",
                }
            )
    return links


def _strip_html(raw: str) -> str:
    return re.sub(r"<[^>]+>", " ", raw or "").strip()


def discover_live_jobs_from_internet(
    db: Session,
    query: str = "Python Backend",
    location: str = "India",
    limit: int = 10,
) -> dict[str, Any]:
    """Fetch live jobs from authorized public APIs (Remotive, Arbeitnow), screen for fraud, and score >=80% match."""
    candidate = db.query(CandidateProfile).filter(CandidateProfile.id == "default-candidate").first()
    candidate_skills = ["python", "fastapi", "postgresql", "docker", "ai", "sql", "java", "backend", "api"]
    if candidate and candidate.verified_facts_json:
        extra = candidate.verified_facts_json.get("skills", [])
        if isinstance(extra, list):
            candidate_skills.extend([str(s).lower() for s in extra])

    discovered: list[dict[str, Any]] = []
    errors: list[str] = []

    # 1. Remotive Public API
    try:
        resp = httpx.get(
            "https://remotive.com/api/remote-jobs",
            params={"search": query, "limit": min(limit, 10)},
            timeout=8.0,
        )
        if resp.status_code == 200:
            for item in resp.json().get("jobs", [])[:limit]:
                desc = _strip_html(item.get("description", ""))[:2000]
                job = job_quality.analyze_and_store_job(
                    db=db,
                    title=item.get("title", "Software Engineer"),
                    company=item.get("company_name", "Remote Company"),
                    application_url=item.get("url", "https://remotive.com"),
                    description=desc or "Remote software engineering role.",
                    company_website=item.get("url"),
                    location=item.get("candidate_required_location", "Worldwide / Remote"),
                )
                match = matching_and_eligibility.evaluate_job_match_and_eligibility(
                    db=db,
                    job_id=job.id,
                    candidate_skills=candidate_skills,
                    required_skills=["python", "backend", "api"],
                    candidate_years_exp=6.0,
                    required_years_exp=3.0,
                    target_country_code="IN" if "india" in location.lower() else "US",
                    employer_offers_sponsorship=True,
                )
                discovered.append(
                    {
                        "id": job.id,
                        "source": "Remotive",
                        "title": job.title,
                        "company": job.company,
                        "location": job.location,
                        "application_url": job.application_url,
                        "status": job.status,
                        "quality_score": job.quality_score,
                        "match_score": match.total_score,
                        "eligible": match.eligible,
                        "recommendation": match.recommendation,
                    }
                )
    except Exception as exc:
        errors.append(f"Remotive fetch error: {exc}")

    # 2. Arbeitnow Public API
    try:
        resp2 = httpx.get("https://www.arbeitnow.com/api/job-board-api", timeout=8.0)
        if resp2.status_code == 200:
            q_lower = query.lower().split()[0] if query.strip() else "engineer"
            items = [
                j
                for j in resp2.json().get("data", [])
                if q_lower in (j.get("title", "") + " " + j.get("description", "")).lower()
            ][: max(1, limit // 2)]
            for item in items:
                desc = _strip_html(item.get("description", ""))[:2000]
                job = job_quality.analyze_and_store_job(
                    db=db,
                    title=item.get("title", "Backend Engineer"),
                    company=item.get("company_name", "Tech Employer"),
                    application_url=item.get("url", "https://www.arbeitnow.com"),
                    description=desc or "Engineering position.",
                    company_website="https://www.arbeitnow.com",
                    location=item.get("location", "Remote"),
                )
                match = matching_and_eligibility.evaluate_job_match_and_eligibility(
                    db=db,
                    job_id=job.id,
                    candidate_skills=candidate_skills,
                    required_skills=["python", "backend"],
                    candidate_years_exp=6.0,
                    required_years_exp=3.0,
                    target_country_code="IN" if "india" in location.lower() else "DE",
                    employer_offers_sponsorship=True,
                )
                discovered.append(
                    {
                        "id": job.id,
                        "source": "Arbeitnow",
                        "title": job.title,
                        "company": job.company,
                        "location": job.location,
                        "application_url": job.application_url,
                        "status": job.status,
                        "quality_score": job.quality_score,
                        "match_score": match.total_score,
                        "eligible": match.eligible,
                        "recommendation": match.recommendation,
                    }
                )
    except Exception as exc:
        errors.append(f"Arbeitnow fetch error: {exc}")

    if discovered:
        notifications.emit_notification(
            db,
            event_type="new_high_match",
            title=f"Discovered {len(discovered)} Live Jobs",
            message=f"Screened {len(discovered)} live internet jobs for '{query}' ({location}).",
        )

    linkedin_links = build_linkedin_search_links(
        [query, "Backend Engineer", "AI Engineer", "Python Developer"],
        [location, "Remote"],
    )

    return {
        "query": query,
        "location": location,
        "discovered_count": len(discovered),
        "jobs": discovered,
        "linkedin_search_links": linkedin_links,
        "errors": errors,
    }
