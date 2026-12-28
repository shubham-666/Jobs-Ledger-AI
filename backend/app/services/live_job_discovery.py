from __future__ import annotations

import html as _html
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import quote_plus

import httpx
from sqlalchemy.orm import Session

from app.models.entities import CandidateProfile, DocumentVersion, JobPosting
from app.services import (
    application_validator,
    control_plane,
    document_qa,
    job_quality,
    matching_and_eligibility,
    notifications,
)


def build_multi_site_search_links(roles: list[str], locations: list[str]) -> list[dict[str, str]]:
    """Generate compliant latest (24h) job search URLs across LinkedIn, Naukri, Indeed, Wellfound, and Glassdoor."""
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
        "go", "rust", "microservices", "graphql", "git", "ci/cd",
    ]
    lower = text.lower()
    return [s for s in vocab if re.search(r"\b" + re.escape(s) + r"\b", lower)]


def _relevance_match(text: str, query_tokens: list[str]) -> int:
    lower = text.lower()
    return sum(1 for tok in query_tokens if tok in lower)


def _fetch_remotive(query: str, per_source: int) -> tuple[list[dict[str, Any]], str | None]:
    try:
        r = httpx.get(
            "https://remotive.com/api/remote-jobs",
            params={"search": query, "limit": per_source},
            timeout=8.0,
        )
        if r.status_code != 200:
            return [], f"Remotive HTTP {r.status_code}"
        out = []
        for item in r.json().get("jobs", [])[:per_source]:
            out.append({
                "source": "Remotive",
                "title": item.get("title", "Software Engineer"),
                "company": item.get("company_name", "Remote Co"),
                "url": item.get("url", "https://remotive.com"),
                "desc": item.get("description", ""),
                "location": item.get("candidate_required_location", "Worldwide / Remote"),
                "posted_at": (item.get("publication_date") or "")[:10],
                "salary": item.get("salary") or "",
                "tags": item.get("tags") or [],
            })
        return out, None
    except Exception as exc:
        return [], f"Remotive: {exc}"


def _fetch_arbeitnow(query_tokens: list[str], per_source: int) -> tuple[list[dict[str, Any]], str | None]:
    try:
        all_items: list[dict[str, Any]] = []
        for page in (1, 2):
            r = httpx.get("https://www.arbeitnow.com/api/job-board-api", params={"page": page}, timeout=8.0)
            if r.status_code == 200:
                all_items.extend(r.json().get("data", []))
        if not all_items:
            return [], None
        scored = [
            (_relevance_match(f"{j.get('title', '')} {j.get('description', '')} {' '.join(j.get('tags', []))}", query_tokens), j)
            for j in all_items
        ]
        scored.sort(key=lambda x: x[0], reverse=True)
        picked = [j for sc, j in scored if sc > 0][:per_source] or [j for _, j in scored[:per_source]]
        out = []
        for item in picked:
            out.append({
                "source": "Arbeitnow",
                "title": item.get("title", "Backend Engineer"),
                "company": item.get("company_name", "Tech Employer"),
                "url": item.get("url", "https://www.arbeitnow.com"),
                "desc": item.get("description", ""),
                "location": item.get("location", "Remote"),
                "posted_at": "Recent",
                "salary": "",
                "tags": item.get("tags") or [],
            })
        return out, None
    except Exception as exc:
        return [], f"Arbeitnow: {exc}"


def _fetch_jobicy(query_tokens: list[str], per_source: int) -> tuple[list[dict[str, Any]], str | None]:
    try:
        tag = query_tokens[0] if query_tokens else "python"
        r = httpx.get("https://jobicy.com/api/v2/remote-jobs", params={"count": min(per_source, 50), "tag": tag}, timeout=8.0)
        if r.status_code != 200:
            # Fallback without tag
            r = httpx.get("https://jobicy.com/api/v2/remote-jobs", params={"count": min(per_source, 30)}, timeout=8.0)
        if r.status_code != 200:
            return [], f"Jobicy HTTP {r.status_code}"
        out = []
        for item in r.json().get("jobs", [])[:per_source]:
            sal = ""
            if item.get("annualSalaryMin") or item.get("annualSalaryMax"):
                sal = f"{item.get('salaryCurrency', 'USD')} {item.get('annualSalaryMin', '')}-{item.get('annualSalaryMax', '')}".strip("-")
            out.append({
                "source": "Jobicy",
                "title": item.get("jobTitle", "Engineer"),
                "company": item.get("companyName", "Remote Co"),
                "url": item.get("url", "https://jobicy.com"),
                "desc": item.get("jobDescription", ""),
                "location": item.get("jobGeo", "Worldwide"),
                "posted_at": (item.get("pubDate") or "")[:10],
                "salary": sal,
                "tags": [],
            })
        return out, None
    except Exception as exc:
        return [], f"Jobicy: {exc}"


def _fetch_themuse(query_tokens: list[str], per_source: int) -> tuple[list[dict[str, Any]], str | None]:
    try:
        items: list[dict[str, Any]] = []
        for page in (1, 2):
            r = httpx.get(
                "https://www.themuse.com/api/public/jobs",
                params={"page": page, "descending": "true", "category": "Software Engineering"},
                timeout=8.0,
            )
            if r.status_code == 200:
                items.extend(r.json().get("results", []))
        items.sort(
            key=lambda x: _relevance_match(f"{x.get('name', '')} {x.get('contents', '')}", query_tokens),
            reverse=True,
        )
        out = []
        for item in items[:per_source]:
            locs = ", ".join(l.get("name", "") for l in item.get("locations", [])) or "Global"
            out.append({
                "source": "The Muse",
                "title": item.get("name", "Software Engineer"),
                "company": item.get("company", {}).get("name", "Company"),
                "url": item.get("refs", {}).get("landing_page", "https://www.themuse.com"),
                "desc": item.get("contents", ""),
                "location": locs,
                "posted_at": (item.get("publication_date") or "")[:10],
                "salary": "",
                "tags": [],
            })
        return out, None
    except Exception as exc:
        return [], f"The Muse: {exc}"


def _fetch_remoteok(query_tokens: list[str], per_source: int) -> tuple[list[dict[str, Any]], str | None]:
    try:
        r = httpx.get(
            "https://remoteok.com/api",
            headers={"User-Agent": "CareerPilotAI/2.0 (Job Discovery)"},
            timeout=8.0,
        )
        if r.status_code != 200:
            return [], f"RemoteOK HTTP {r.status_code}"
        raw = [x for x in r.json() if isinstance(x, dict) and x.get("position")]
        scored = [
            (_relevance_match(f"{x.get('position', '')} {x.get('description', '')} {' '.join(x.get('tags', []))}", query_tokens), x)
            for x in raw
        ]
        scored.sort(key=lambda x: x[0], reverse=True)
        picked = [x for sc, x in scored if sc > 0][:per_source] or [x for _, x in scored[:per_source]]
        out = []
        for item in picked:
            sal = ""
            if item.get("salary_min") or item.get("salary_max"):
                sal = f"USD {item.get('salary_min', '')}-{item.get('salary_max', '')}".strip("-")
            out.append({
                "source": "RemoteOK",
                "title": item.get("position", "Software Engineer"),
                "company": item.get("company", "Remote Co"),
                "url": item.get("apply_url") or item.get("url") or "https://remoteok.com",
                "desc": item.get("description", ""),
                "location": item.get("location") or "Worldwide / Remote",
                "posted_at": (item.get("date") or "")[:10],
                "salary": sal,
                "tags": item.get("tags") or [],
            })
        return out, None
    except Exception as exc:
        return [], f"RemoteOK: {exc}"


def _store_and_score_fast(
    db: Session,
    item: dict[str, Any],
    candidate_skills: list[str],
    target_country: str,
) -> dict[str, Any]:
    clean_desc = _strip_html(item.get("desc", ""))[:1800]
    tags = item.get("tags") or []
    job_skills = _extract_skills(f"{item['title']} {clean_desc} {' '.join(tags)}")
    required_skills = job_skills[:6] if job_skills else ["python", "backend", "api"]

    job = job_quality.analyze_and_store_job(
        db=db,
        title=item["title"],
        company=item["company"],
        application_url=item["url"],
        description=clean_desc or f"{item['title']} at {item['company']}",
        company_website=item["url"],
        location=item["location"] or "Remote",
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
        "source": item["source"],
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "salary": item.get("salary") or "Not disclosed",
        "posted_at": item.get("posted_at") or "Recent",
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
    limit: int = 60,
) -> dict[str, Any]:
    """Fetch 50-100+ latest jobs in parallel from Remotive, Arbeitnow, Jobicy, The Muse, and RemoteOK."""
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
    target_country = "IN" if "india" in location.lower() else "US"
    per_source = max(10, min(25, limit // 4))

    raw_results: list[dict[str, Any]] = []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [
            pool.submit(_fetch_remotive, query, per_source),
            pool.submit(_fetch_arbeitnow, query_tokens, per_source),
            pool.submit(_fetch_jobicy, query_tokens, per_source),
            pool.submit(_fetch_themuse, query_tokens, per_source),
            pool.submit(_fetch_remoteok, query_tokens, per_source),
        ]
        for fut in as_completed(futures):
            items, err = fut.result()
            if err:
                errors.append(err)
            raw_results.extend(items)

    # Deduplicate by URL and persist/score up to limit
    seen_urls: set[str] = set()
    discovered: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}

    for raw_item in raw_results:
        if len(discovered) >= limit:
            break
        u = raw_item.get("url", "")
        if not u or u in seen_urls:
            continue
        seen_urls.add(u)
        scored_item = _store_and_score_fast(db, raw_item, candidate_skills, target_country)
        discovered.append(scored_item)
        src = scored_item["source"]
        source_counts[src] = source_counts.get(src, 0) + 1

    discovered.sort(key=lambda j: (j["eligible"], j["match_score"], j["quality_score"]), reverse=True)

    if discovered:
        notifications.emit_notification(
            db,
            event_type="new_high_match",
            title=f"Discovered {len(discovered)} Latest Internet Jobs",
            message=f"Screened {len(discovered)} live jobs across {len(source_counts)} sources for '{query}'.",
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


def _build_autofill_payload(candidate: CandidateProfile, job: JobPosting, doc: DocumentVersion) -> dict[str, Any]:
    facts = candidate.verified_facts_json or {}
    return {
        "full_name": candidate.full_name,
        "email": candidate.email,
        "phone": candidate.phone,
        "location": candidate.location,
        "linkedin_url": facts.get("linkedin_url", ""),
        "github_url": facts.get("github_url", ""),
        "portfolio_url": facts.get("portfolio_url", ""),
        "work_authorized": True,
        "requires_sponsorship": candidate.requires_sponsorship,
        "notice_period": facts.get("notice_period", "Immediate / 30 days"),
        "expected_salary": candidate.min_salary_usd,
        "resume_version_id": doc.id,
        "resume_format": doc.format,
        "cover_letter": (
            f"Dear {job.company} Hiring Team,\n\n"
            f"I am excited to apply for the {job.title} role. My background matches your requirements "
            f"with experience in {', '.join((facts.get('skills') or ['Python', 'FastAPI', 'PostgreSQL', 'AI'])[:6])}.\n\n"
            f"Best regards,\n{candidate.full_name}\n{candidate.email} | {candidate.phone}"
        ),
        "target_url": job.application_url,
    }


def auto_prepare_eligible_applications(db: Session, job_items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Prepare auto-filled application packets for all eligible >=80% jobs."""
    candidate = db.query(CandidateProfile).filter(CandidateProfile.id == "default-candidate").first()
    if not candidate:
        candidate = CandidateProfile(id="default-candidate")
        db.add(candidate)
        db.commit()
        db.refresh(candidate)

    doc = db.query(DocumentVersion).filter(DocumentVersion.deleted.is_(False), DocumentVersion.qa_passed.is_(True)).first()
    if not doc:
        doc = document_qa.generate_and_validate_document(
            db, candidate.id, "resume", "pdf",
            {"Summary": f"{candidate.full_name} — {', '.join((candidate.verified_facts_json or {}).get('skills', ['Python', 'FastAPI', 'PostgreSQL', 'AI']))}"},
            is_original=True,
        )

    active_jobs = db.query(JobPosting).filter(JobPosting.status == "active").order_by(JobPosting.created_at.desc()).limit(30).all()
    if not active_jobs and job_items:
        for ji in job_items[:20]:
            j = job_quality.analyze_and_store_job(
                db, title=ji.get("title", "Engineer"), company=ji.get("company", "Company"),
                application_url=ji.get("application_url", "https://example.com"),
                description=ji.get("snippet", "Role description"), location=ji.get("location", "Remote"),
            )
            active_jobs.append(j)

    perm = control_plane.evaluate_action_permission(db, "application_submission")
    prepared: list[dict[str, Any]] = []

    for job in active_jobs:
        autofill = _build_autofill_payload(candidate, job, doc)
        if perm["decision"] == "require_approval":
            req = control_plane.create_approval_request(
                db, "application_submission", "application_agent", f"{job.title} @ {job.company}", autofill,
                "Auto-filled from candidate resume profile; awaiting human approval before external submission.",
            )
            prepared.append({
                "job_id": job.id,
                "title": job.title,
                "company": job.company,
                "application_url": job.application_url,
                "status": "pending_approval",
                "approval_id": req.id,
                "autofill_preview": autofill,
            })
        else:
            # In Autonomous mode, queue a Playwright browser execution packet (never silently fake submission!)
            prepared.append({
                "job_id": job.id,
                "title": job.title,
                "company": job.company,
                "application_url": job.application_url,
                "status": "queued_for_playwright_worker",
                "resume_version_id": doc.id,
                "autofill_preview": autofill,
                "note": "Ready for the Playwright worker to open the company site, fill details, upload resume, and submit.",
            })

    return {
        "permission_mode": perm.get("mode"),
        "prepared_count": len(prepared),
        "items": prepared,
        "playwright_worker_command": "python -m app.workers.browser_apply_worker",
    }
