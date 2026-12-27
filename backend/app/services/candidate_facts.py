from __future__ import annotations

from typing import Any
from sqlalchemy.orm import Session

from app.models.v2_entities import CandidateFact, FactCorrectionHistory


VALID_STATUSES = {"verified", "user_unverified", "ai_suggestion", "unknown"}


def add_candidate_fact(
    db: Session,
    user_id: str,
    candidate_id: str,
    category: str,
    fact_key: str,
    value: Any,
    source: str,
    verification_status: str = "user_unverified",
    confidence: float = 1.0,
) -> CandidateFact:
    """Store a candidate fact with provenance. AI suggestions can never start as verified."""
    if verification_status not in VALID_STATUSES:
        raise ValueError(f"Invalid verification_status: {verification_status}")
    if source == "ai_suggestion" and verification_status == "verified":
        raise PermissionError("AI suggestions cannot be automatically marked as verified facts.")

    fact = CandidateFact(
        user_id=user_id,
        candidate_id=candidate_id,
        category=category,
        fact_key=fact_key,
        value_json=value,
        source=source,
        verification_status=verification_status,
        confidence=confidence,
    )
    db.add(fact)
    db.commit()
    db.refresh(fact)
    return fact


def update_candidate_fact(
    db: Session,
    user_id: str,
    fact_id: str,
    new_value: Any,
    new_status: str,
    changed_by: str,
    reason: str = "",
) -> CandidateFact:
    """Update a candidate fact with tenant isolation and immutable correction history."""
    if new_status not in VALID_STATUSES:
        raise ValueError(f"Invalid verification_status: {new_status}")
    if changed_by == "ai_agent" and new_status == "verified":
        raise PermissionError("AI agents cannot promote facts to verified without explicit user confirmation.")

    fact = db.query(CandidateFact).filter(CandidateFact.id == fact_id, CandidateFact.user_id == user_id).first()
    if not fact:
        raise PermissionError("Fact not found or access denied for this tenant")

    history = FactCorrectionHistory(
        fact_id=fact.id,
        previous_value=fact.value_json,
        new_value=new_value,
        previous_status=fact.verification_status,
        new_status=new_status,
        changed_by=changed_by,
        reason=reason,
    )
    fact.value_json = new_value
    fact.verification_status = new_status
    db.add(history)
    db.commit()
    db.refresh(fact)
    return fact


def list_candidate_facts(db: Session, user_id: str) -> list[CandidateFact]:
    return db.query(CandidateFact).filter(CandidateFact.user_id == user_id).order_by(CandidateFact.created_at.desc()).all()
