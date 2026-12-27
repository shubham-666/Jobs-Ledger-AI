from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.models.entities import JobPosting
from app.services.security_defence import scan_and_wrap_untrusted_data

SCAM_PHRASES = [
    (re.compile(r"wire\s+transfer|western\s+union|crypto\s+deposit|pay\s+for\s+training|registration\s+fee", re.IGNORECASE), "Requests upfront payment or wire transfer"),
    (re.compile(r"send\s+(your\s+)?(ssn|social\s+security|bank\s+account|passport)\s+(now|immediately)", re.IGNORECASE), "Requests sensitive identity/bank details prematurely"),
    (re.compile(r"telegram\s+interview\s+only|whatsapp\s+hr\s+manager\s+only", re.IGNORECASE), "Unverified off-platform messaging-only interview"),
    (re.compile(r"\$\s*\d{3,4}\s*/\s*(hour|hr)\b", re.IGNORECASE), "Implausibly high hourly compensation"),
]

MISLEADING_PHRASES = [
    (re.compile(r"entry\s+level.*10\+\s*years|junior.*8\+\s*years", re.IGNORECASE), "Misleading seniority vs years-of-experience requirement"),
    (re.compile(r"unlimited\s+earning\s+potential.*100%\s+commission", re.IGNORECASE), "Commission-only disguised as salaried role"),
]


def analyze_and_store_job(
    db: Session,
    title: str,
    company: str,
    application_url: str,
    description: str,
    company_website: str | None = None,
    location: str = "Remote",
    salary_min: float | None = None,
    salary_max: float | None = None,
    posted_at: datetime | None = None,
    expires_at: datetime | None = None,
    url_status_code: int = 200,
) -> JobPosting:
    """Analyze a job posting for quality & fraud signals with confidence and evidence (Requirement E)."""
    # Treat external description strictly as untrusted data (Requirement C)
    scan = scan_and_wrap_untrusted_data(description, source_type="job_description", source_url=application_url)

    now = datetime.now(timezone.utc)
    posted = posted_at or now
    flags: list[str] = []
    evidence: list[dict[str, str]] = []
    risk_score = 0.0

    # 1. Expired job
    if expires_at is not None:
        exp = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)
        if exp < now:
            flags.append("expired_job")
            evidence.append({"signal": "expired_job", "detail": f"Listing expired at {exp.isoformat()}"})
            risk_score += 0.4

    # 2. Broken application URL
    if url_status_code >= 400 or not application_url.startswith(("http://", "https://")):
        flags.append("broken_application_url")
        evidence.append({"signal": "broken_application_url", "detail": f"URL returned HTTP {url_status_code} ({application_url})"})
        risk_score += 0.35

    # 3. Missing company information
    if not company.strip() or company.strip().lower() in ("confidential", "unknown", "n/a") or not company_website:
        flags.append("missing_company_info")
        evidence.append({"signal": "missing_company_info", "detail": "Missing or generic company name / no official company website"})
        risk_score += 0.25

    # 4. Suspicious employer domain mismatch
    if company_website and application_url:
        web_host = (urlparse(company_website).hostname or "").lower()
        app_host = (urlparse(application_url).hostname or "").lower()
        known_ats = ("greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com", "linkedin.com", "indeed.com", "example.com")
        if web_host and app_host and web_host not in app_host and not any(app_host.endswith(k) for k in known_ats):
            flags.append("suspicious_employer")
            evidence.append({"signal": "suspicious_employer", "detail": f"Application host '{app_host}' does not match company website '{web_host}' or known ATS"})
            risk_score += 0.3

    # 5. Inconsistent compensation
    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        flags.append("inconsistent_compensation")
        evidence.append({"signal": "inconsistent_compensation", "detail": f"salary_min ({salary_min}) > salary_max ({salary_max})"})
        risk_score += 0.25
    elif salary_max is not None and salary_max > 1_000_000:
        flags.append("inconsistent_compensation")
        evidence.append({"signal": "inconsistent_compensation", "detail": f"Implausible compensation upper bound: ${salary_max:,.0f}"})
        risk_score += 0.3

    # 6. Potential job scams
    for pat, msg in SCAM_PHRASES:
        if pat.search(scan.sanitized_text):
            flags.append("potential_scam")
            evidence.append({"signal": "potential_scam", "detail": msg})
            risk_score += 0.45

    # 7. Misleading job description
    for pat, msg in MISLEADING_PHRASES:
        if pat.search(scan.sanitized_text):
            flags.append("misleading_description")
            evidence.append({"signal": "misleading_description", "detail": msg})
            risk_score += 0.25

    if scan.injection_detected:
        flags.append("prompt_injection_in_description")
        evidence.append({"signal": "prompt_injection_in_description", "detail": "Untrusted job description contained instruction-injection patterns"})
        risk_score += 0.35

    # 8. Duplicate / Reposted job detection
    norm_text = re.sub(r"\s+", " ", f"{title.lower().strip()}|{company.lower().strip()}|{scan.sanitized_text.lower().strip()}")
    content_hash = hashlib.sha256(norm_text.encode("utf-8")).hexdigest()
    existing = db.query(JobPosting).filter(JobPosting.content_hash == content_hash).first()
    if existing:
        age_days = (now - (existing.posted_at if existing.posted_at.tzinfo else existing.posted_at.replace(tzinfo=timezone.utc))).days
        if age_days >= 14:
            flags.append("reposted_job")
            evidence.append({"signal": "reposted_job", "detail": f"Reposted listing matching job {existing.id} from {age_days} days ago"})
            risk_score += 0.2
        else:
            flags.append("duplicate_posting")
            evidence.append({"signal": "duplicate_posting", "detail": f"Duplicate of existing job {existing.id}"})
            risk_score += 0.3

    fraud_confidence = round(min(1.0, risk_score), 2)
    quality_score = round(max(0.0, 1.0 - fraud_confidence), 2)

    if "potential_scam" in flags or fraud_confidence >= 0.7:
        status = "scam"
    elif "expired_job" in flags:
        status = "expired"
    elif "duplicate_posting" in flags:
        status = "duplicate"
    elif fraud_confidence >= 0.35:
        status = "suspicious"
    else:
        status = "active"

    job = JobPosting(
        title=title,
        company=company,
        company_website=company_website,
        application_url=application_url,
        location=location,
        salary_min=salary_min,
        salary_max=salary_max,
        description=scan.sanitized_text,
        posted_at=posted,
        expires_at=expires_at,
        url_status_code=url_status_code,
        status=status,
        quality_score=quality_score,
        fraud_confidence=fraud_confidence,
        fraud_flags=sorted(set(flags)),
        fraud_evidence=evidence,
        content_hash=content_hash,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job
