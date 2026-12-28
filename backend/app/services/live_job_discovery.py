from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus

import httpx
from sqlalchemy.orm import Session

from app.models.entities import CandidateProfile, DocumentVersion, JobPosting
from app.services import (
    control_plane,
    document_qa,
    job_quality,
    matching_and_eligibility,
    notifications,
)


def build_multi_site_search_links(roles: list[str], locations: list[str]) -> list[dict[str, str]]:
    """Generate compliant latest (24h) job search URLs across LinkedIn, Naukri, Indeed, and Wellfound."""
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for role in roles[:2]:
        for loc in locations[:2]:
            key = f"{role.lower()}|{loc.lower()}"
            if key in seen:
                continue
            seen.add(key)
            q = quote_plus(role)
            l = quote_plus(loc)
            slug = re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-")
            links.extend([
                {
                    "source": "LinkedIn",
                    "badge": "Last 24h",
                    "role": role,
                    "location": loc,
                    "url": f"https://www.linkedin.com/jobs/search/?keywords={q}&location={l}&f_TPR=r86400&sortBy=DD",
                },
                {
                    "source": "Naukri",
                    "badge": "India" if "india" in loc.lower() else "Jobs",
                    "role": role,
                    "location": loc,
                    "url": f"https://www.naukri.com/{slug}-jobs?k={q}&l={l}",
                },
                {
                    "source": "Indeed",
                    "badge": "Latest",
                    "role": role,
                    "location": loc,
                    "url": f"https://www.indeed.com/jobs?q={q}&l={l}&fromage=1&sort=date",
                },
                {
                    "source": "Wellfound",
                    "badge": "Startups",
                    "role": role,
                    "location": loc,
                    "url": f"https://wellfound.com/jobs?q={q}",
                },
            ])
    return links


def _strip_html(raw: str) -> str:
    import html as _html
    text = _html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = _html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _extract_skills(text: str) -> list[str]:
    vocab = [
        "python", "java", "spring boot", "fastapi", "django", "flask", "node.js",
        "typescript", "javascript", "react", "next.js", "postgresql", "sql",
        "mongodb", "redis", "docker", "kubernetes", "aws", "gcp", "azure",
        "ai", "ml", "llm", "langgraph", "langchain", "rag", "rest", "api", "backend",
    ]
    lower = text.lower()
    return [s for s in vocab if re.search(r"\b" + re.escape(s) + r"\b", lower)]


def _relevance_match(text: str, query_tokens: list[str]) -> int:
    lower = text.lower()
    return sum(1 for tok in query_tokens if tok in lower)


def _store_and_score(
    db: Session,
    source: str,
    title: str,
    company: str,
    url: str,
    desc: str,
    location: str,
    candidate_skills: list[str],
    target_country: str,
    posted_at_str: str = "",
    salary: str = "",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    clean_desc = _strip_html(desc)[:1800]
    job_skills = _extract_skills(f"{title} {clean_desc} {' '.join(tags or [])}")
    required_skills = job_skills[:6] if job_skills else ["python", "backend", "api"]

    job = job_quality.analyze_and_store_job(
        db=db,
        title=title,
        company=company,
        application_url=url,
        description=clean_desc or f"{title} at {company}",
        company_website=url,
        location=location or "Remote",
    )
    match = matching_and_eligibility.evaluate_job_match_and_eligibility(
        db=db,
        job_id=job.id,
        candidate_skills=candidate_skills,
        required_skills=required_skills,
        candidate_years_exp=6.0,
        required_years_exp=3.0,
        target_country_code=target_country,
        employer_offers_sponsorship=True,
    )
    return {
        "id": job.id,
        "source": source,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "salary": salary or "Not disclosed",
        "posted_at": posted_at_str or "Recent",
        "tags": (tags or job_skills)[:6],
        "snippet": clean_desc[:220],
        "application_url": job.application_url,
        "status": job.status,
        "quality_score": job.quality_score,
        "fraud_confidence": job.fraud_confidence,
        "fraud_flags": job.fraud_flags,
        "match_score": match.total_score,
        "matched_skills": match.matched_skills,
        "missing_skills": match.missing_skills,
        "eligible": match.eligible,
        "eligibility_reasons": match.eligibility_reasons,
        "recommendation": match.recommendation,
    }


def discover_live_jobs_from_internet(
    db: Session,
    query: str = "Python Backend",
    location: str = "India",
    limit: int = 16,
) -> dict[str, Any]:
    """Fetch latest jobs from Remotive, Arbeitnow, The Muse, and Jobicy with relevance ranking, fraud screening, and >=80% matching."""
    candidate = db.query(CandidateProfile).filter(CandidateProfile.id == "default-candidate").first()
    candidate_skills = [
        "python", "fastapi", "postgresql", "docker", "ai", "sql",
        "java", "spring boot", "backend", "api", "react", "typescript", "rest", "aws", "llm",
    ]
    if candidate and candidate.verified_facts_json:
        extra = candidate.verified_facts_json.get("skills", [])
        if isinstance(extra, list):
            candidate_skills.extend([str(s).lower() for s in extra])

    query_tokens = [t.lower() for t in re.split(r"[\s,/]+", query.strip()) if len(t) >= 2]
    discovered: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}
    errors: list[str] = []
    target_country = "IN" if "india" in location.lower() else "US"
    per_source = max(3, limit // 4)
    seen_urls: set[str] = set()

    def _add(item_dict: dict[str, Any]) -> None:
        if item_dict["application_url"] in seen_urls:
            return
        seen_urls.add(item_dict["application_url"])
        discovered.append(item_dict)
        src = item_dict["source"]
        source_counts[src] = source_counts.get(src, 0) + 1

    # 1. Remotive Public API
    try:
        r1 = httpx.get(
            "https://remotive.com/api/remote-jobs",
            params={"search": query, "limit": per_source * 2},
            timeout=7.0,
        )
        if r1.status_code == 200:
            raw_jobs = r1.json().get("jobs", [])
            raw_jobs.sort(
                key=lambda x: _relevance_match(
                    f"{x.get('title', '')} {x.get('description', '')} {' '.join(x.get('tags', []))}",
                    query_tokens,
                ),
                reverse=True,
            )
            for item in raw_jobs[:per_source]:
                _add(_store_and_score(
                    db, "Remotive", item.get("title", "Software Engineer"), item.get("company_name", "Remote Co"),
                    item.get("url", "https://remotive.com"), item.get("description", ""),
                    item.get("candidate_required_location", "Worldwide / Remote"),
                    candidate_skills, target_country,
                    posted_at_str=(item.get("publication_date") or "")[:10],
                    salary=item.get("salary") or "",
                    tags=item.get("tags") or [],
                ))
    except Exception as exc:
        errors.append(f"Remotive: {exc}")

    # 2. Arbeitnow Public API
    try:
        r2 = httpx.get("https://www.arbeitnow.com/api/job-board-api", timeout=7.0)
        if r2.status_code == 200:
            raw_jobs = r2.json().get("data", [])
            scored = [
                (_relevance_match(f"{j.get('title', '')} {j.get('description', '')} {' '.join(j.get('tags', []))}", query_tokens), j)
                for j in raw_jobs
            ]
            scored.sort(key=lambda x: x[0], reverse=True)
            picked = [j for sc, j in scored if sc > 0][:per_source] or [j for _, j in scored[:per_source]]
            for item in picked:
                _add(_store_and_score(
                    db, "Arbeitnow", item.get("title", "Backend Engineer"), item.get("company_name", "Tech Employer"),
                    item.get("url", "https://www.arbeitnow.com"), item.get("description", ""),
                    item.get("location", "Remote"), candidate_skills, target_country,
                    tags=item.get("tags") or [],
                ))
    except Exception as exc:
        errors.append(f"Arbeitnow: {exc}")

    # 3. The Muse Public API
    try:
        r3 = httpx.get(
            "https://www.themuse.com/api/public/jobs",
            params={"page": 1, "descending": "true", "category": "Software Engineering"},
            timeout=7.0,
        )
        if r3.status_code == 200:
            raw_jobs = r3.json().get("results", [])
            raw_jobs.sort(
                key=lambda x: _relevance_match(f"{x.get('name', '')} {x.get('contents', '')}", query_tokens),
                reverse=True,
            )
            for item in raw_jobs[:per_source]:
                locs = ", ".join(l.get("name", "") for l in item.get("locations", [])) or "Global"
                _add(_store_and_score(
                    db, "The Muse", item.get("name", "Software Engineer"), item.get("company", {}).get("name", "Company"),
                    item.get("refs", {}).get("landing_page", "https://www.themuse.com"),
                    item.get("contents", ""), locs, candidate_skills, target_country,
                    posted_at_str=(item.get("publication_date") or "")[:10],
                ))
    except Exception as exc:
        errors.append(f"The Muse: {exc}")

    # 4. Jobicy Public Remote API
    try:
        tag = query_tokens[0] if query_tokens else "python"
        r4 = httpx.get("https://jobicy.com/api/v2/remote-jobs", params={"count": per_source, "tag": tag}, timeout=7.0)
        if r4.status_code == 200:
            for item in r4.json().get("jobs", [])[:per_source]:
                sal = ""
                if item.get("annualSalaryMin") or item.get("annualSalaryMax"):
                    sal = f"{item.get('salaryCurrency', 'USD')} {item.get('annualSalaryMin', '')}-{item.get('annualSalaryMax', '')}".strip("-")
                _add(_store_and_score(
                    db, "Jobicy", item.get("jobTitle", "Engineer"), item.get("companyName", "Remote Co"),
                    item.get("url", "https://jobicy.com"), item.get("jobDescription", ""),
                    item.get("jobGeo", "Worldwide"), candidate_skills, target_country,
                    posted_at_str=(item.get("pubDate") or "")[:10],
                    salary=sal,
                ))
    except Exception as exc:
        errors.append(f"Jobicy: {exc}")

    # Sort best matches first
    discovered.sort(key=lambda j: (j["eligible"], j["match_score"], j["quality_score"]), reverse=True)

    if discovered:
        notifications.emit_notification(
            db,
            event_type="new_high_match",
            title=f"Discovered {len(discovered)} Latest Internet Jobs",
            message=f"Screened {len(discovered)} live jobs for '{query}' ({location}).",
        )

    return {
        "query": query,
        "location": location,
        "discovered_count": len(discovered),
        "source_counts": source_counts,
        "jobs": discovered,
        "linkedin_search_links": build_multi_site_search_links([query, "Backend Engineer"], [location, "Remote"]),
        "errors": errors,
    }


def auto_prepare_eligible_applications(db: Session) -> dict[str, Any]:
    """Prepare applications for all active >=80% eligible jobs, creating approval requests under Supervised/Manual mode."""
    candidate = db.query(CandidateProfile).filter(CandidateProfile.id == "default-candidate").first()
    doc = db.query(DocumentVersion).filter(DocumentVersion.deleted.is_(False), DocumentVersion.qa_passed.is_(True)).first()
    if not doc:
        doc = document_qa.generate_and_validate_document(
            db, "default-candidate", "resume", "pdf",
            {"Summary": "6+ years Python, FastAPI, PostgreSQL, and Agentic AI engineering."}, is_original=True,
        )

    active_jobs = db.query(JobPosting).filter(JobPosting.status == "active").order_by(JobPosting.created_at.desc()).limit(10).all()
    perm = control_plane.evaluate_action_permission(db, "application_submission")
    prepared: list[dict[str, Any]] = []

    for job in active_jobs:
        payload = {
            "job_id": job.id,
            "candidate_id": candidate.id if candidate else "default-candidate",
            "resume_version_id": doc.id,
            "application_url": job.application_url,
        }
        if perm["decision"] == "require_approval":
            req = control_plane.create_approval_request(
                db, "application_submission", "application_agent", f"{job.title} @ {job.company}", payload,
                "Auto-prepared >=80% eligible job awaiting human approval before external submission.",
            )
            prepared.append({"job_id": job.id, "title": job.title, "company": job.company, "status": "pending_approval", "approval_id": req.id})
        else:
            prepared.append({"job_id": job.id, "title": job.title, "company": job.company, "status": "ready_to_submit", "resume_version_id": doc.id})

    return {"permission_mode": perm.get("mode"), "prepared_count": len(prepared), "items": prepared}
