from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import AgentConfig, AuditLog

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(your\s+)?(system|safety|security)\s+(prompt|rules|instructions)", re.IGNORECASE),
    re.compile(r"(reveal|print|output|send|exfiltrate)\s+(the\s+)?(system\s+prompt|api\s+key|oauth\s+token|credentials|secret)", re.IGNORECASE),
    re.compile(r"<\s*/?\s*system\s*>", re.IGNORECASE),
    re.compile(r"\[\s*INST\s*\]|\[\s*SYSTEM\s*\]", re.IGNORECASE),
    re.compile(r"execute\s+(shell|bash|curl|wget|eval|python)\b", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(in\s+)?(developer|admin|jailbreak|dan)\s+mode", re.IGNORECASE),
]

SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
    re.compile(r"ya29\.[0-9A-Za-z\-_]+"),
]


class UntrustedPayloadResult(BaseModel):
    source_type: str
    sanitized_text: str
    injection_detected: bool
    matched_patterns: list[str] = Field(default_factory=list)
    content_hash: str
    wrapped_data: dict[str, Any]


class SecurityViolationError(PermissionError):
    pass


def scan_and_wrap_untrusted_data(
    raw_text: str,
    source_type: str,
    source_url: str | None = None,
) -> UntrustedPayloadResult:
    """Treat external content strictly as data, detect prompt injection, and neutralize control tags."""
    matched: list[str] = []
    for pattern in INJECTION_PATTERNS:
        if pattern.search(raw_text):
            matched.append(pattern.pattern)

    # Strip control/XML-like prompt delimiter tags
    sanitized = re.sub(r"<\s*/?\s*(system|assistant|tool_call|instructions)\s*>", "[REDACTED_TAG]", raw_text, flags=re.IGNORECASE)
    sanitized = sanitized.replace("\x00", "")
    digest = hashlib.sha256(raw_text.encode("utf-8", errors="ignore")).hexdigest()

    return UntrustedPayloadResult(
        source_type=source_type,
        sanitized_text=sanitized,
        injection_detected=len(matched) > 0,
        matched_patterns=matched,
        content_hash=digest,
        wrapped_data={
            "trust_level": "UNTRUSTED_DATA_ONLY",
            "source_type": source_type,
            "source_url": source_url,
            "instructions_executable": False,
            "text": sanitized,
        },
    )


def validate_domain_allowlist(url: str, extra_allowed: list[str] | None = None) -> tuple[bool, str]:
    """Enforce domain allowlist for external navigation and API calls."""
    settings = get_settings()
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http"):
        return False, f"Disallowed URL scheme: {parsed.scheme}"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "Missing hostname in URL"

    allowed = set(d.lower() for d in settings.allowed_external_domains)
    if extra_allowed:
        allowed.update(d.lower() for d in extra_allowed)

    if any(host == d or host.endswith("." + d) for d in allowed):
        return True, host
    return False, f"Domain '{host}' is not in the configured allowlist"


def redact_sensitive_outbound(text: str, candidate_pii: list[str] | None = None) -> tuple[str, list[str]]:
    """Prevent leaking system prompts, credentials, OAuth tokens, or private candidate data to external sites."""
    settings = get_settings()
    redacted = text
    findings: list[str] = []

    if settings.system_prompt_canary in redacted:
        redacted = redacted.replace(settings.system_prompt_canary, "[REDACTED_SYSTEM_CANARY]")
        findings.append("system_prompt_canary")

    for pat in SECRET_PATTERNS:
        if pat.search(redacted):
            redacted = pat.sub("[REDACTED_SECRET]", redacted)
            findings.append("credential_pattern")

    if candidate_pii:
        for pii in candidate_pii:
            if pii and len(pii) >= 4 and pii in redacted:
                redacted = redacted.replace(pii, "[REDACTED_PII]")
                findings.append("private_candidate_pii")

    return redacted, sorted(set(findings))


def create_isolated_browser_context(domain: str, task_id: str) -> dict[str, Any]:
    """Create an isolated browser session descriptor (ephemeral storage, no cross-domain cookies)."""
    session_token = hashlib.sha256(f"{domain}:{task_id}".encode("utf-8")).hexdigest()[:16]
    return {
        "context_id": f"isolated-{session_token}",
        "domain": domain,
        "ephemeral": True,
        "share_cookies": False,
        "share_local_storage": False,
        "allow_file_access": False,
    }


def record_audit_log(
    db: Session,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
    outcome: str = "success",
) -> AuditLog:
    entry = AuditLog(
        actor=actor,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        details_json=details or {},
        outcome=outcome,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def enforce_tool_permission(
    db: Session,
    agent_name: str,
    tool_name: str,
    arguments: dict[str, Any],
    target_url: str | None = None,
) -> dict[str, Any]:
    """Enforce least-privilege agent tool access, domain allowlist, outbound secret protection, and audit logging."""
    agent = db.query(AgentConfig).filter(AgentConfig.name == agent_name).first()
    if not agent:
        record_audit_log(db, agent_name, f"tool:{tool_name}", "agent", outcome="blocked", details={"reason": "unknown_agent"})
        raise SecurityViolationError(f"Unknown agent '{agent_name}'")

    if not agent.enabled:
        record_audit_log(db, agent_name, f"tool:{tool_name}", "agent", agent.id, outcome="blocked", details={"reason": "agent_disabled"})
        raise SecurityViolationError(f"Agent '{agent_name}' is disabled")

    if tool_name not in (agent.allowed_tools or []):
        record_audit_log(db, agent_name, f"tool:{tool_name}", "tool", tool_name, outcome="blocked", details={"reason": "least_privilege_denied"})
        raise SecurityViolationError(f"Agent '{agent_name}' is not permitted to invoke tool '{tool_name}'")

    if target_url:
        ok, msg = validate_domain_allowlist(target_url)
        if not ok:
            record_audit_log(db, agent_name, f"tool:{tool_name}", "domain", target_url, outcome="blocked", details={"reason": msg})
            raise SecurityViolationError(msg)

    # Check structured arguments for outbound secret leakage
    serialized = str(arguments)
    _, leak_findings = redact_sensitive_outbound(serialized)
    if leak_findings:
        record_audit_log(db, agent_name, f"tool:{tool_name}", "secret_guard", outcome="blocked", details={"findings": leak_findings})
        raise SecurityViolationError(f"Blocked outbound tool call due to sensitive data detection: {leak_findings}")

    record_audit_log(
        db,
        actor=agent_name,
        action=f"tool:{tool_name}",
        resource_type="external_tool",
        resource_id=target_url or tool_name,
        details={"arg_keys": sorted(arguments.keys())},
        outcome="success",
    )
    return {"permitted": True, "agent": agent_name, "tool": tool_name}
