# ADR-003: Multi-Tenant Isolation, Authentication, and Prompt-Injection Defence

## Status
Accepted

## Context
CareerPilot AI handles sensitive PII, OAuth tokens, and untrusted external job/email content.

## Decision
- Enforce server-side JWT/session authentication with PBKDF2-HMAC-SHA256 password hashing, token revocation (logout all devices), and strict `user_id` tenant scoping derived solely from verified session tokens (never client-supplied IDs).
- Wrap all external inputs (job descriptions, emails, DOM) as `UNTRUSTED_DATA_ONLY`, enforce least-privilege agent tool allowlists, domain allowlists, and outbound secret/PII redaction.

## Consequences
- Eliminates cross-tenant data leakage (IDOR) and prevents untrusted external text from invoking privileged tools.
