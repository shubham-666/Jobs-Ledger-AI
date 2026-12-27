from __future__ import annotations

from typing import Any
from sqlalchemy.orm import Session

from app.models.entities import Notification, NotificationPreference

NOTIFICATION_EVENT_TYPES = [
    "new_high_match",
    "application_submitted",
    "application_failed",
    "pending_approval",
    "recruiter_reply",
    "interview_invite",
    "upcoming_followup",
    "cloud_failure",
    "budget_alert",
    "security_event",
]


def emit_notification(
    db: Session,
    event_type: str,
    title: str,
    message: str,
    severity: str = "info",
    metadata: dict[str, Any] | None = None,
) -> Notification | None:
    pref = db.query(NotificationPreference).filter(NotificationPreference.event_type == event_type).first()
    if pref and not pref.enabled:
        return None

    notif = Notification(
        event_type=event_type,
        severity=severity,
        title=title,
        message=message,
        metadata_json=metadata or {},
    )
    db.add(notif)
    db.commit()
    db.refresh(notif)
    return notif


def set_notification_preference(db: Session, event_type: str, enabled: bool, channel: str = "in_app") -> NotificationPreference:
    if event_type not in NOTIFICATION_EVENT_TYPES:
        raise ValueError(f"Unsupported notification event_type: {event_type}")
    pref = db.query(NotificationPreference).filter(NotificationPreference.event_type == event_type).first()
    if not pref:
        pref = NotificationPreference(event_type=event_type, enabled=enabled, channel=channel)
        db.add(pref)
    else:
        pref.enabled = enabled
        pref.channel = channel
    db.commit()
    db.refresh(pref)
    return pref


def list_notifications(db: Session, unread_only: bool = False, limit: int = 50) -> list[Notification]:
    q = db.query(Notification)
    if unread_only:
        q = q.filter(Notification.read.is_(False))
    return q.order_by(Notification.created_at.desc()).limit(limit).all()
