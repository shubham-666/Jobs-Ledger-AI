from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.v2_entities import InterviewRecord, JobSourceRegistry


def schedule_interview_round(
    db: Session,
    user_id: str,
    application_id: str,
    round_num: int,
    stage_name: str,
    scheduled_at: datetime,
    calendar_event_uid: str,
    meeting_link: str | None = None,
) -> InterviewRecord:
    """Schedule an interview round while preventing duplicate calendar events via DB unique constraint."""
    rec = InterviewRecord(
        user_id=user_id,
        application_id=application_id,
        round_num=round_num,
        stage_name=stage_name,
        scheduled_at=scheduled_at,
        meeting_link=meeting_link,
        calendar_event_uid=calendar_event_uid,
    )
    db.add(rec)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ValueError(f"Duplicate calendar event UID '{calendar_event_uid}' prevented.") from exc
    db.refresh(rec)
    return rec


def update_interview_outcome(
    db: Session,
    user_id: str,
    interview_id: str,
    outcome: str,
    feedback: str = "",
    offer_amount_usd: float | None = None,
    negotiation_status: str | None = None,
) -> InterviewRecord:
    rec = db.query(InterviewRecord).filter(InterviewRecord.id == interview_id, InterviewRecord.user_id == user_id).first()
    if not rec:
        raise PermissionError("Interview record not found or access denied")
    rec.outcome = outcome
    rec.feedback = feedback
    if offer_amount_usd is not None:
        rec.offer_amount_usd = offer_amount_usd
    if negotiation_status is not None:
        rec.negotiation_status = negotiation_status
    db.commit()
    db.refresh(rec)
    return rec


def register_job_source(
    db: Session,
    source_name: str,
    integration_type: str,
    tos_url: str,
    api_docs_url: str | None = None,
    automation_permitted: bool = True,
    rate_limit_per_min: int = 30,
) -> JobSourceRegistry:
    src = db.query(JobSourceRegistry).filter(JobSourceRegistry.source_name == source_name).first()
    if not src:
        src = JobSourceRegistry(
            source_name=source_name,
            integration_type=integration_type,
            tos_url=tos_url,
            api_docs_url=api_docs_url,
            automation_permitted=automation_permitted,
            suspended=not automation_permitted,
            rate_limit_per_min=rate_limit_per_min,
        )
        db.add(src)
    else:
        src.automation_permitted = automation_permitted
        src.suspended = not automation_permitted
        src.last_verified_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(src)
    return src


def assert_source_permitted(db: Session, source_name: str) -> JobSourceRegistry:
    src = db.query(JobSourceRegistry).filter(JobSourceRegistry.source_name == source_name).first()
    if not src or src.suspended or not src.automation_permitted:
        raise PermissionError(f"Job source '{source_name}' is suspended or lacks automation permission.")
    return src
