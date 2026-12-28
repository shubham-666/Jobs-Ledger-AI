from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Section K: Strict Source-Specific Compliance Permission Registry
# ---------------------------------------------------------------------------
PERMISSION_STATES = {
    "OFFICIAL_API_ALLOWED",
    "OFFICIAL_AUTOMATION_ALLOWED",
    "EMPLOYER_PORTAL_AUTOMATION_ALLOWED",
    "HUMAN_ASSISTED_ONLY",
    "AUTOMATION_PROHIBITED",
    "PERMISSION_UNKNOWN",
}

DEFAULT_SOURCE_COMPLIANCE: dict[str, str] = {
    "remotive": "OFFICIAL_API_ALLOWED",
    "arbeitnow": "OFFICIAL_API_ALLOWED",
    "jobicy": "OFFICIAL_API_ALLOWED",
    "themuse": "OFFICIAL_API_ALLOWED",
    "remoteok": "OFFICIAL_API_ALLOWED",
    "greenhouse": "OFFICIAL_API_ALLOWED",
    "lever": "OFFICIAL_API_ALLOWED",
    "ashby": "OFFICIAL_API_ALLOWED",
    "linkedin": "HUMAN_ASSISTED_ONLY",
    "naukri": "HUMAN_ASSISTED_ONLY",
    "indeed": "HUMAN_ASSISTED_ONLY",
    "glassdoor": "HUMAN_ASSISTED_ONLY",
    "wellfound": "HUMAN_ASSISTED_ONLY",
}


def resolve_source_permission(source_or_host: str) -> str:
    """Default to HUMAN_ASSISTED_ONLY whenever permission is unknown (Section K)."""
    key = (source_or_host or "").strip().lower()
    for name, state in DEFAULT_SOURCE_COMPLIANCE.items():
        if name in key:
            return state
    return "HUMAN_ASSISTED_ONLY"


def is_automation_allowed(permission_state: str) -> bool:
    if permission_state in ("PERMISSION_UNKNOWN", "HUMAN_ASSISTED_ONLY", "AUTOMATION_PROHIBITED"):
        return False
    return permission_state in (
        "OFFICIAL_API_ALLOWED",
        "OFFICIAL_AUTOMATION_ALLOWED",
        "EMPLOYER_PORTAL_AUTOMATION_ALLOWED",
    )


# ---------------------------------------------------------------------------
# Section B: Smart Job Redirection & ATS Platform Detection
# ---------------------------------------------------------------------------
ATS_PATTERNS: list[tuple[str, str, bool]] = [
    ("myworkdayjobs.com", "Workday", True),
    ("greenhouse.io", "Greenhouse", False),
    ("lever.co", "Lever", False),
    ("ashbyhq.com", "Ashby", False),
    ("smartrecruiters.com", "SmartRecruiters", True),
    ("oraclecloud.com", "Oracle Recruiting Cloud", True),
    ("icims.com", "iCIMS", True),
    ("linkedin.com", "LinkedIn", True),
    ("naukri.com", "Naukri", True),
    ("indeed.com", "Indeed", True),
]


def inspect_job_destination(application_url: str, employer_name: str = "") -> dict[str, Any]:
    """Verify destination domain, identify ATS platform, check account requirement and compliance state."""
    parsed = urlparse(application_url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        return {
            "valid": False,
            "reason": "Invalid or missing application URL/domain",
            "host": host,
            "platform": "Unknown",
            "account_required": False,
            "permission_state": "AUTOMATION_PROHIBITED",
            "automation_allowed": False,
        }

    platform = "Direct Employer Portal"
    account_required = False
    for pattern, name, req_acc in ATS_PATTERNS:
        if pattern in host:
            platform = name
            account_required = req_acc
            break

    perm = resolve_source_permission(host)
    return {
        "valid": True,
        "employer": employer_name,
        "application_url": application_url,
        "host": host,
        "platform": platform,
        "account_required": account_required,
        "permission_state": perm,
        "automation_allowed": is_automation_allowed(perm),
    }


# ---------------------------------------------------------------------------
# Section C: Encrypted Employer Credential Vault (Zero Plaintext / Zero Reuse)
# ---------------------------------------------------------------------------
def generate_strong_password(length: int = 20) -> str:
    """Generate a unique cryptographically strong password with upper, lower, digit, and symbol."""
    length = max(16, length)
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*_-+"
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("!@#$%^&*_-+"),
    ]
    chars.extend(secrets.choice(alphabet) for _ in range(length - 4))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _derive_vault_key() -> bytes:
    secret = os.environ.get("CAREERPILOT_JWT_SECRET", "dev-vault-key-change-in-prod")
    return hashlib.sha256(secret.encode("utf-8")).digest()


def _encrypt_secret(plaintext: str) -> str:
    """Authenticated stream XOR + HMAC envelope using stdlib (zero extra dependencies)."""
    key = _derive_vault_key()
    nonce = os.urandom(16)
    stream = hashlib.sha256(key + nonce).digest()
    raw = plaintext.encode("utf-8")
    ct = bytes(b ^ stream[i % len(stream)] for i, b in enumerate(raw))
    mac = hashlib.sha256(key + nonce + ct).digest()[:16]
    return base64.urlsafe_b64encode(nonce + mac + ct).decode("ascii")


def _decrypt_secret(token: str) -> str:
    key = _derive_vault_key()
    blob = base64.urlsafe_b64decode(token.encode("ascii"))
    nonce, mac, ct = blob[:16], blob[16:32], blob[32:]
    expected = hashlib.sha256(key + nonce + ct).digest()[:16]
    if not secrets.compare_digest(mac, expected):
        raise ValueError("Vault integrity check failed")
    stream = hashlib.sha256(key + nonce).digest()
    pt = bytes(b ^ stream[i % len(stream)] for i, b in enumerate(ct))
    return pt.decode("utf-8")


# In-memory vault store indexed by normalized domain (backed by audit events; replaceable by KMS/DB table)
_EMPLOYER_VAULT: dict[str, dict[str, Any]] = {}


def create_or_get_employer_credential(
    employer_domain: str,
    account_email: str,
    permission_state: str = "EMPLOYER_PORTAL_AUTOMATION_ALLOWED",
) -> dict[str, Any]:
    """Check existing account first to avoid duplicates; generate unique encrypted password if allowed."""
    if not is_automation_allowed(permission_state):
        raise PermissionError(f"Automated account registration prohibited for permission_state={permission_state}")
    domain = urlparse(employer_domain if "://" in employer_domain else f"https://{employer_domain}").hostname or employer_domain
    domain = domain.lower().strip()
    if domain in _EMPLOYER_VAULT:
        rec = _EMPLOYER_VAULT[domain]
        return {
            "domain": domain,
            "account_email": rec["account_email"],
            "created": False,
            "status": "existing_account_reused",
            "password_masked": "••••••••••••",
        }

    if not account_email or "@" not in account_email:
        raise ValueError("Valid authorized candidate email is required")

    pw = generate_strong_password(20)
    enc = _encrypt_secret(pw)
    _EMPLOYER_VAULT[domain] = {
        "domain": domain,
        "account_email": account_email,
        "encrypted_password": enc,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    return {
        "domain": domain,
        "account_email": account_email,
        "created": True,
        "status": "created_and_encrypted",
        "password_masked": "••••••••••••",
    }


def list_vault_accounts() -> list[dict[str, Any]]:
    return [
        {"domain": v["domain"], "account_email": v["account_email"], "created_at": v["created_at"], "password_masked": "••••••••••••"}
        for v in _EMPLOYER_VAULT.values()
    ]


def delete_vault_account(employer_domain: str) -> bool:
    return _EMPLOYER_VAULT.pop(employer_domain.lower().strip(), None) is not None


# ---------------------------------------------------------------------------
# Section D: Authorized Email OTP Retrieval & Expiry Validation
# ---------------------------------------------------------------------------
OTP_CODE_RE = re.compile(r"\b(\d{4,8})\b")


def extract_authorized_email_otp(
    sender_email: str,
    recipient_email: str,
    expected_recipient: str,
    expected_employer_domain: str,
    subject: str,
    body: str,
    received_at: datetime,
    ttl_minutes: int = 10,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Extract a 4-8 digit OTP only when sender domain, recipient, context, and expiry all match."""
    current = now or datetime.now(timezone.utc)
    if recipient_email.strip().lower() != expected_recipient.strip().lower():
        return {"ok": False, "reason": "Recipient email does not match authorized candidate email"}

    sender_domain = sender_email.split("@")[-1].lower().strip() if "@" in sender_email else ""
    target_dom = expected_employer_domain.lower().strip()
    if not sender_domain or (target_dom not in sender_domain and sender_domain not in target_dom):
        return {"ok": False, "reason": f"Sender domain '{sender_domain}' does not match employer domain '{target_dom}'"}

    context = f"{subject} {body}".lower()
    if not any(k in context for k in ("otp", "verification code", "verify your email", "one-time", "security code", "confirm your")):
        return {"ok": False, "reason": "Email does not appear to be a verification OTP message"}

    rec_dt = received_at if received_at.tzinfo else received_at.replace(tzinfo=timezone.utc)
    if current > rec_dt + timedelta(minutes=ttl_minutes):
        return {"ok": False, "reason": "OTP email has expired", "expired": True}

    match = OTP_CODE_RE.search(body)
    if not match:
        return {"ok": False, "reason": "No numeric OTP code found in message"}

    return {
        "ok": True,
        "otp": match.group(1),
        "sender_domain": sender_domain,
        "expires_at": (rec_dt + timedelta(minutes=ttl_minutes)).isoformat(),
    }


# ---------------------------------------------------------------------------
# Sections E & F: Intelligent Semantic Form Mapping & Missing-Fact Guard
# ---------------------------------------------------------------------------
NEVER_FABRICATE_FIELDS = {
    "years_experience",
    "current_salary",
    "expected_salary",
    "notice_period",
    "visa_status",
    "citizenship",
    "disability",
    "criminal_history",
    "certifications",
    "legal_declaration",
}

SEMANTIC_RULES: list[tuple[list[str], str]] = [
    (["full name", "your name", "candidate name"], "full_name"),
    (["email", "e-mail"], "email"),
    (["phone", "mobile", "contact number"], "phone"),
    (["location", "city", "address"], "location"),
    (["linkedin"], "linkedin_url"),
    (["github"], "github_url"),
    (["portfolio", "website"], "portfolio_url"),
    (["notice period", "availability"], "notice_period"),
    (["sponsorship", "visa"], "requires_sponsorship"),
    (["salary", "compensation", "ctc"], "expected_salary"),
    (["years of experience", "total experience"], "years_experience"),
    (["citizenship", "nationality"], "citizenship"),
    (["disability"], "disability"),
    (["criminal", "felony", "conviction"], "criminal_history"),
    (["declaration", "certify", "legal"], "legal_declaration"),
]


def map_form_fields_to_verified_facts(
    field_labels: list[str],
    verified_profile: dict[str, Any],
) -> dict[str, Any]:
    """Map semantic form labels to verified candidate facts. Never fabricate unknown sensitive fields."""
    mapped: list[dict[str, Any]] = []
    missing_user_action: list[str] = []

    for label in field_labels:
        low = (label or "").lower().strip()
        target_key = None
        for keywords, key in SEMANTIC_RULES:
            if any(kw in low for kw in keywords):
                target_key = key
                break

        if not target_key:
            mapped.append({"label": label, "value": None, "status": "UNMAPPED", "confidence": 0.0})
            missing_user_action.append(label)
            continue

        val = verified_profile.get(target_key)
        if val is None or val == "":
            mapped.append({
                "label": label,
                "field_key": target_key,
                "value": None,
                "status": "NEEDS_USER_ACTION",
                "source": "missing_verified_fact",
                "confidence": 0.0,
            })
            missing_user_action.append(label)
        else:
            mapped.append({
                "label": label,
                "field_key": target_key,
                "value": val,
                "status": "RESOLVED",
                "source": "verified_profile",
                "confidence": 0.95,
            })

    return {
        "overall_status": "NEEDS_USER_ACTION" if missing_user_action else "READY",
        "fields": mapped,
        "missing_fields": missing_user_action,
    }


# ---------------------------------------------------------------------------
# Section L: Latest-Job Success Metrics
# ---------------------------------------------------------------------------
def compute_latest_job_metrics(
    jobs: list[dict[str, Any]],
    applications: list[dict[str, Any]],
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    jobs_24h = 0
    jobs_eligible_80 = 0
    expired_avoided = 0

    for j in jobs:
        if j.get("status") == "expired":
            expired_avoided += 1
        if (j.get("match_score") or 0) >= 80 and j.get("eligible") is not False:
            jobs_eligible_80 += 1
        posted = str(j.get("posted_at") or "")
        if len(posted) >= 10:
            try:
                dt = datetime.fromisoformat(posted[:10]).replace(tzinfo=timezone.utc)
                if (now - dt).total_seconds() <= 86400 * 2:
                    jobs_24h += 1
            except Exception:
                pass

    status_counts: dict[str, int] = {}
    for a in applications:
        st = str(a.get("status", "")).lower()
        status_counts[st] = status_counts.get(st, 0) + 1

    return {
        "jobs_total_discovered": len(jobs),
        "jobs_last_24h": jobs_24h,
        "jobs_eligible_80_plus": jobs_eligible_80,
        "expired_jobs_avoided": expired_avoided,
        "applications_prepared": status_counts.get("validated", 0) + status_counts.get("drafted", 0),
        "applications_submitted": status_counts.get("submitted", 0),
        "applications_needs_reconciliation": status_counts.get("needs_reconciliation", 0),
        "applications_needs_user_action": status_counts.get("needs_user_action", 0),
        "applications_failed": status_counts.get("failed", 0),
    }
