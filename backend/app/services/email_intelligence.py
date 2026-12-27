from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import EmailIntegration, EmailThread
from app.services.notifications import emit_notification
from app.services.security_defence import record_audit_log, scan_and_wrap_untrusted_data


def get_or_create_email_integration(db: Session) -> EmailIntegration:
    integ = db.query(EmailIntegration).filter(EmailIntegration.id == 1).first()
    if not integ:
        integ = EmailIntegration(id=1, provider="gmail", oauth_connected=False)
        db.add(integ)
        db.commit()
        db.refresh(integ)
    return integ


def connect_gmail_oauth(db: Session, account_email: str, token_ref: str) -> EmailIntegration:
    integ = get_or_create_email_integration(db)
    integ.oauth_connected = True
    integ.account_email = account_email
    integ.token_ref = token_ref  # opaque reference only
    db.commit()
    db.refresh(integ)
    record_audit_log(db, "user", "oauth:connect_gmail", "email_integration", "1", {"account_email": account_email})
    return integ


def revoke_gmail_oauth(db: Session) -> EmailIntegration:
    integ = get_or_create_email_integration(db)
    integ.oauth_connected = False
    integ.token_ref = None
    db.commit()
    db.refresh(integ)
    record_audit_log(db, "user", "oauth:revoke_gmail", "email_integration", "1")
    return integ


def classify_email_reply(raw_body: str, subject: str = "") -> dict[str, Any]:
    """Safely classify an untrusted incoming email reply."""
    scan = scan_and_wrap_untrusted_data(f"{subject}\n{raw_body}", source_type="recruiter_email")
    text = scan.sanitized_text.lower()

    if re.search(r"unsubscribe|opt[\s-]?out|remove me from|do not contact|stop emailing", text):
        classification = "opt_out"
    elif re.search(r"delivery status notification|undeliverable|address not found|550 5\.1\.1|mailer-daemon|bounced", text):
        classification = "bounce"
    elif re.search(r"schedule an interview|interview invitation|availability for a call|calendly\.com|zoom\.us", text):
        classification = "interview_invite"
    elif re.search(r"unfortunately|moved forward with other|not selected|position has been filled", text):
        classification = "rejection"
    elif re.search(r"out of office|auto-reply|automatic reply", text):
        classification = "auto_reply"
    elif re.search(r"interested in your profile|love to chat|recruiter|next steps|resume looks great", text):
        classification = "recruiter_interest"
    else:
        classification = "general_reply"

    return {
        "classification": classification,
        "bounced": classification == "bounce",
        "opt_out_requested": classification == "opt_out",
        "cancel_follow_up": classification in ("opt_out", "bounce", "interview_invite", "rejection", "recruiter_interest"),
        "injection_detected": scan.injection_detected,
        "sanitized_snippet": scan.sanitized_text[:280],
    }


def send_tracked_email(
    db: Session,
    recipient_email: str,
    subject: str,
    body: str,
    thread_id: str | None = None,
) -> EmailThread:
    settings = get_settings()
    integ = get_or_create_email_integration(db)
    if not integ.oauth_connected:
        raise PermissionError("Gmail OAuth is not connected")

    # Respect opt-out / unsubscribe
    opted_out = (
        db.query(EmailThread)
        .filter(EmailThread.recipient_email == recipient_email, EmailThread.opt_out_requested.is_(True))
        .first()
    )
    if opted_out:
        record_audit_log(db, "email_agent", "email:blocked_opt_out", "email", recipient_email, outcome="blocked")
        raise PermissionError(f"Recipient '{recipient_email}' has opted out / unsubscribed.")

    # Enforce sending quotas
    if integ.sent_today >= settings.daily_email_quota or integ.sent_this_hour >= settings.hourly_email_quota:
        raise RuntimeError("Email sending quota exceeded")

    ext_id = thread_id or f"thr-{uuid.uuid4().hex[:12]}"
    thread = db.query(EmailThread).filter(EmailThread.external_thread_id == ext_id).first()
    if not thread:
        thread = EmailThread(
            external_thread_id=ext_id,
            recipient_email=recipient_email,
            subject=subject,
            classification="outbound",
            delivery_status="sent",
            last_message_snippet=body[:240],
        )
        db.add(thread)
    else:
        thread.last_message_snippet = body[:240]
        thread.delivery_status = "sent"

    integ.sent_today += 1
    integ.sent_this_hour += 1
    db.commit()
    db.refresh(thread)
    record_audit_log(db, "email_agent", "email:sent", "email_thread", thread.id, {"recipient": recipient_email})
    return thread


def sync_reply_to_thread(
    db: Session,
    external_thread_id: str,
    reply_body: str,
    subject: str = "",
) -> EmailThread:
    thread = db.query(EmailThread).filter(EmailThread.external_thread_id == external_thread_id).first()
    if not thread:
        raise ValueError(f"Email thread '{external_thread_id}' not found")

    result = classify_email_reply(reply_body, subject=subject or thread.subject)
    thread.classification = result["classification"]
    thread.bounced = result["bounced"]
    thread.opt_out_requested = result["opt_out_requested"]
    thread.follow_up_cancelled = result["cancel_follow_up"]
    thread.delivery_status = "bounced" if result["bounced"] else "delivered"
    thread.last_message_snippet = result["sanitized_snippet"]
    db.commit()
    db.refresh(thread)

    if result["classification"] == "interview_invite":
        emit_notification(
            db,
            event_type="interview_invite",
            title=f"Interview Invitation: {thread.subject}",
            message=f"Interview invitation detected from {thread.recipient_email}. Follow-ups cancelled.",
            severity="info",
            metadata={"thread_id": thread.external_thread_id},
        )
    elif result["classification"] in ("recruiter_interest", "general_reply"):
        emit_notification(
            db,
            event_type="recruiter_reply",
            title=f"Recruiter Reply: {thread.subject}",
            message=f"Reply received from {thread.recipient_email} ({result['classification']}).",
            severity="info",
            metadata={"thread_id": thread.external_thread_id},
        )
    return thread
