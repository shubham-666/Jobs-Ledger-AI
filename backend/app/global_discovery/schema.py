"""Section 5 — Normalized Global Job Schema & Honest Data Extraction Utilities.

Never fabricates missing publication dates, salaries, or sponsorship facts.
"""
from __future__ import annotations

import hashlib
import html as _html
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field

KNOWN_SKILLS = [
    "python", "fastapi", "django", "flask", "java", "spring boot", "spring", "kotlin",
    "javascript", "typescript", "react", "next.js", "node.js", "go", "golang", "rust",
    "postgresql", "mysql", "mongodb", "redis", "docker", "kubernetes", "aws", "gcp", "azure",
    "terraform", "graphql", "rest api", "microservices", "kafka", "rabbitmq", "celery",
    "machine learning", "llm", "langchain", "langgraph", "rag", "pytorch", "tensorflow",
    "sql", "spark", "airflow", "playwright", "pytest", "ci/cd",
]

SPONSORSHIP_POS = ("visa sponsorship available", "sponsorship provided", "will sponsor", "relocation and visa")
SPONSORSHIP_NEG = ("no sponsorship", "not able to sponsor", "unable to sponsor", "must be authorized without sponsorship", "no visa sponsorship")


class NormalizedJob(BaseModel):
    id: str
    source_id: str
    source_job_id: str = ""
    title: str
    company: str
    company_domain: str = ""
    canonical_url: str
    application_url: str
    location: str = "Not specified"
    country: str = "Unknown"
    remote_mode: str = "unknown"  # remote, hybrid, onsite, unknown
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    published_at: str | None = None  # ISO date YYYY-MM-DD ONLY when provided by source; never invented
    first_seen_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    last_verified_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: str = "active"  # active, expired, suspicious, scam
    sponsorship_status: str = "unknown"  # sponsored, not_sponsored, unknown
    sponsorship_confidence: float = 0.0
    experience_min_years: float | None = None
    experience_max_years: float | None = None
    skills: list[str] = Field(default_factory=list)
    qualifications: list[str] = Field(default_factory=list)
    description: str = ""
    ats_provider: str | None = None
    authenticity_score: float = 1.0
    authenticity_flags: list[str] = Field(default_factory=list)
    freshness_bucket: str = "unknown"  # 24h, 3d, 7d, older, unknown
    dedup_key: str = ""
    raw_attribution: str = ""
    is_direct_employer: bool = False


def clean_text(raw: str | None, max_len: int = 2000) -> str:
    if not raw:
        return ""
    txt = _html.unescape(_html.unescape(str(raw)))
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:max_len]


def is_valid_http_url(url: str | None) -> bool:
    if not url:
        return False
    p = urlparse(str(url).strip())
    return p.scheme in ("http", "https") and bool(p.hostname) and "." in p.hostname


def extract_domain(url: str | None) -> str:
    if not is_valid_http_url(url):
        return ""
    return (urlparse(str(url)).hostname or "").lower().removeprefix("www.")


def parse_iso_date_strict(raw: Any) -> str | None:
    """Return YYYY-MM-DD strictly from real source data, or None if unavailable/invalid."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            ts = raw / 1000.0 if raw > 1e12 else raw
            if ts <= 0:
                return None
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        except Exception:
            return None
    s = str(raw).strip()
    if not s or s.lower() in ("recent", "unknown", "n/a", "none", "null"):
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        try:
            datetime.fromisoformat(m.group(1))
            return m.group(1)
        except Exception:
            return None
    try:
        # Handle RFC-2822 dates from RSS feeds
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(s)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return None


def compute_freshness_bucket(published_at: str | None, now: datetime | None = None) -> tuple[str, int]:
    """Classify strictly from published_at; never substitute first_seen_at as publication date."""
    if not published_at:
        return ("unknown", 99)
    try:
        dt = datetime.fromisoformat(published_at[:10]).replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        age_hours = (current - dt).total_seconds() / 3600.0
        if age_hours < -24:  # obviously invalid far-future date
            return ("unknown", 99)
        if age_hours <= 24:
            return ("24h", 0)
        if age_hours <= 72:
            return ("3d", 1)
        if age_hours <= 168:
            return ("7d", 2)
        return ("older", 3)
    except Exception:
        return ("unknown", 99)


def normalize_country_and_remote(location: str | None, remote_flag: bool | None = None) -> tuple[str, str]:
    loc = (location or "").strip()
    low = loc.lower()
    if remote_flag is True or "remote" in low or "work from home" in low or "anywhere" in low:
        remote_mode = "remote"
    elif "hybrid" in low:
        remote_mode = "hybrid"
    elif loc:
        remote_mode = "onsite"
    else:
        remote_mode = "unknown"

    country_map = {
        "IN": ("india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "delhi", "noida", "gurgaon", "chennai"),
        "US": ("united states", "usa", "us only", "san francisco", "new york", "austin", "seattle", "boston"),
        "GB": ("united kingdom", "uk", "london", "manchester", "edinburgh"),
        "DE": ("germany", "berlin", "munich", "hamburg", "frankfurt"),
        "CA": ("canada", "toronto", "vancouver", "montreal"),
        "AU": ("australia", "sydney", "melbourne"),
        "SG": ("singapore",),
        "AE": ("dubai", "uae", "abu dhabi"),
        "NL": ("netherlands", "amsterdam"),
        "IE": ("ireland", "dublin"),
    }
    country = "Global / Remote" if remote_mode == "remote" and not loc else "Unknown"
    for code, tokens in country_map.items():
        if any(t in low for t in tokens):
            country = code
            break
    return country, remote_mode


def extract_salary_currency(raw: str | None) -> tuple[float | None, float | None, str | None]:
    if not raw:
        return (None, None, None)
    s = str(raw).replace(",", "").strip()
    currency = None
    if "₹" in s or "inr" in s.lower() or "lpa" in s.lower():
        currency = "INR"
    elif "£" in s or "gbp" in s.lower():
        currency = "GBP"
    elif "€" in s or "eur" in s.lower():
        currency = "EUR"
    elif "$" in s or "usd" in s.lower():
        currency = "USD"
    matches = re.findall(r"(\d+(?:\.\d+)?)\s*(k|lpa)?", s.lower())
    if not matches:
        return (None, None, currency)
    vals: list[float] = []
    for num_str, suffix in matches:
        val = float(num_str)
        if suffix == "k":
            val *= 1000.0
        elif suffix == "lpa":
            val *= 100000.0
        vals.append(val)
    s_min = vals[0]
    s_max = vals[1] if len(vals) > 1 else s_min
    return (s_min, s_max, currency)


def extract_sponsorship(text: str) -> tuple[str, float]:
    low = (text or "").lower()
    if any(p in low for p in SPONSORSHIP_NEG):
        return ("not_sponsored", 0.9)
    if any(p in low for p in SPONSORSHIP_POS):
        return ("sponsored", 0.85)
    return ("unknown", 0.0)


def extract_experience_years(text: str) -> tuple[float | None, float | None]:
    low = (text or "").lower()
    m_range = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(\d+(?:\.\d+)?)\s*\+?\s*years?", low)
    if m_range:
        return (float(m_range.group(1)), float(m_range.group(2)))
    m_min = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*years?\s*(?:of)?\s*exp", low)
    if m_min:
        return (float(m_min.group(1)), None)
    return (None, None)


def extract_skills(text: str) -> list[str]:
    low = (text or "").lower()
    found: list[str] = []
    for sk in KNOWN_SKILLS:
        pat = r"\b" + re.escape(sk) + r"\b"
        if re.search(pat, low):
            found.append(sk)
    return found


def make_dedup_key(company: str, title: str, location: str = "") -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", f"{company} {title}".lower()).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def build_normalized_job(
    *,
    source_id: str,
    source_job_id: str,
    title: str,
    company: str,
    application_url: str,
    location: str = "",
    description: str = "",
    raw_published_at: Any = None,
    raw_salary: str | None = None,
    remote_flag: bool | None = None,
    ats_provider: str | None = None,
    is_direct_employer: bool = False,
    expired: bool = False,
    attribution: str = "",
) -> NormalizedJob:
    clean_desc = clean_text(description)
    pub = parse_iso_date_strict(raw_published_at)
    bucket, _ = compute_freshness_bucket(pub)
    country, remote_mode = normalize_country_and_remote(location, remote_flag)
    sal_min, sal_max, curr = extract_salary_currency(raw_salary)
    sp_status, sp_conf = extract_sponsorship(clean_desc)
    exp_min, exp_max = extract_experience_years(clean_desc)
    skills = extract_skills(f"{title} {clean_desc}")
    flags: list[str] = []
    score = 1.0
    status = "expired" if expired else "active"

    if not is_valid_http_url(application_url):
        flags.append("invalid_application_url")
        score -= 0.6
        status = "suspicious"
    if not company or company.strip().lower() in ("unknown", "confidential", "n/a"):
        flags.append("missing_company_info")
        score -= 0.25
    scam_terms = ("registration fee", "pay to apply", "whatsapp only", "telegram only", "guaranteed income")
    if any(t in clean_desc.lower() for t in scam_terms):
        flags.append("scam_signal")
        score -= 0.7
        status = "scam"

    dedup = make_dedup_key(company, title, location)
    jid = hashlib.sha256(f"{source_id}|{source_job_id}|{application_url}".encode("utf-8")).hexdigest()[:20]

    return NormalizedJob(
        id=jid,
        source_id=source_id,
        source_job_id=str(source_job_id or ""),
        title=clean_text(title, 256),
        company=clean_text(company, 256) or "Unknown",
        company_domain=extract_domain(application_url),
        canonical_url=application_url.strip(),
        application_url=application_url.strip(),
        location=clean_text(location, 256) or "Not specified",
        country=country,
        remote_mode=remote_mode,
        salary_min=sal_min,
        salary_max=sal_max,
        salary_currency=curr,
        published_at=pub,
        status=status,
        sponsorship_status=sp_status,
        sponsorship_confidence=sp_conf,
        experience_min_years=exp_min,
        experience_max_years=exp_max,
        skills=skills,
        description=clean_desc,
        ats_provider=ats_provider,
        authenticity_score=max(0.0, round(score, 2)),
        authenticity_flags=flags,
        freshness_bucket=bucket,
        dedup_key=dedup,
        raw_attribution=attribution or f"{source_id}",
        is_direct_employer=is_direct_employer,
    )
