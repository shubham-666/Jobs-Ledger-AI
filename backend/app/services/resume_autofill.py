from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import CandidateProfile
from app.services import candidate_facts

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{3,5}\)?[\s\-]?)?\d{3,5}[\s\-]?\d{4}")
LINKEDIN_RE = re.compile(r"https?://(?:www\.)?linkedin\.com/in/[A-Za-z0-9\-_/%]+", re.IGNORECASE)
GITHUB_RE = re.compile(r"https?://(?:www\.)?github\.com/[A-Za-z0-9\-_]+", re.IGNORECASE)
URL_RE = re.compile(r"https?://[A-Za-z0-9.\-]+\.[A-Za-z]{2,}(?:/[^\s,)]*)?", re.IGNORECASE)

SKILL_VOCAB = [
    "python", "java", "spring boot", "fastapi", "django", "flask", "node.js",
    "typescript", "javascript", "react", "next.js", "postgresql", "mysql", "sql",
    "mongodb", "redis", "docker", "kubernetes", "aws", "gcp", "azure", "git",
    "ci/cd", "ai", "ml", "llm", "langgraph", "langchain", "rag", "rest api", "graphql",
    "microservices", "playwright", "temporal", "tailwind", "html", "css",
]


def extract_profile_from_resume_text(text: str) -> dict[str, Any]:
    """Parse structured contact details, links, and skills from untrusted resume text."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    guessed_name = ""
    for ln in lines[:4]:
        # Skip lines that look like email/phone/URL or section headers
        if "@" in ln or "http" in ln.lower() or any(ch.isdigit() for ch in ln):
            continue
        words = ln.split()
        if 1 < len(words) <= 4 and all(w.replace(".", "").isalpha() for w in words):
            guessed_name = ln
            break

    email_match = EMAIL_RE.search(text or "")
    phone_match = PHONE_RE.search(text or "")
    linkedin_match = LINKEDIN_RE.search(text or "")
    github_match = GITHUB_RE.search(text or "")

    portfolio = ""
    for u in URL_RE.findall(text or ""):
        low = u.lower()
        if "linkedin.com" not in low and "github.com" not in low:
            portfolio = u
            break

    lower_text = (text or "").lower()
    skills = [s for s in SKILL_VOCAB if s in lower_text]

    return {
        "full_name": guessed_name,
        "email": email_match.group(0) if email_match else "",
        "phone": phone_match.group(0).strip() if phone_match else "",
        "linkedin_url": linkedin_match.group(0) if linkedin_match else "",
        "github_url": github_match.group(0) if github_match else "",
        "portfolio_url": portfolio,
        "skills": skills,
    }


def apply_extracted_fields_to_profile(
    db: Session,
    extracted: dict[str, Any],
    candidate_id: str = "default-candidate",
    user_id: str = "default-user",
) -> dict[str, Any]:
    """Save extracted resume details to CandidateProfile and record them as user_unverified facts."""
    profile = db.query(CandidateProfile).filter(CandidateProfile.id == candidate_id).first()
    if not profile:
        profile = CandidateProfile(id=candidate_id)
        db.add(profile)
        db.commit()
        db.refresh(profile)

    if extracted.get("full_name"):
        profile.full_name = extracted["full_name"]
    if extracted.get("email"):
        profile.email = extracted["email"]
    if extracted.get("phone"):
        profile.phone = extracted["phone"]

    facts_meta = dict(profile.verified_facts_json or {})
    if extracted.get("linkedin_url"):
        facts_meta["linkedin_url"] = extracted["linkedin_url"]
    if extracted.get("github_url"):
        facts_meta["github_url"] = extracted["github_url"]
    if extracted.get("portfolio_url"):
        facts_meta["portfolio_url"] = extracted["portfolio_url"]
    if extracted.get("skills"):
        merged = sorted(set((facts_meta.get("skills") or []) + extracted["skills"]))
        facts_meta["skills"] = merged
    profile.verified_facts_json = facts_meta
    db.commit()
    db.refresh(profile)

    # Record provenance per Master Prompt Section 3 (unverified until user confirms)
    for k in ("full_name", "email", "phone", "linkedin_url", "github_url", "skills"):
        val = extracted.get(k)
        if val:
            candidate_facts.add_candidate_fact(
                db=db,
                user_id=user_id,
                candidate_id=candidate_id,
                category="resume_extract",
                fact_key=k,
                value=val,
                source="resume_parse",
                verification_status="user_unverified",
                confidence=0.85,
            )

    return {
        "full_name": profile.full_name,
        "email": profile.email,
        "phone": profile.phone,
        "location": profile.location,
        "requires_sponsorship": profile.requires_sponsorship,
        "min_salary_usd": profile.min_salary_usd,
        "verified_facts": profile.verified_facts_json,
    }
