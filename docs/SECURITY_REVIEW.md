# CareerPilot AI — Security Review Summary

## Threat Model & Mitigations Implemented
1. **Prompt Injection via Untrusted Data (Req C)**
   - External job descriptions, recruiter emails, and browser DOM content are wrapped with `trust_level = "UNTRUSTED_DATA_ONLY"` and `instructions_executable = False` via `scan_and_wrap_untrusted_data`.
   - Known instruction-override patterns and control tags (`<system>`, `[INST]`, etc.) are detected, stripped, and logged to `AuditLog` + `security_event` notifications.
2. **Least-Privilege Tool Access & Domain Allowlist (Req C)**
   - Each agent in `AgentConfig` has an explicit `allowed_tools` list; `enforce_tool_permission` rejects unauthorized tool invocations and logs blocked attempts.
   - `validate_domain_allowlist` restricts external URLs to configured ATS/job board domains.
3. **Credential & PII Exfiltration Prevention (Req C)**
   - `redact_sensitive_outbound` scans outbound tool arguments for system prompt canaries, API key/OAuth token patterns, and candidate PII before allowing execution.
   - OAuth integrations store opaque `token_ref` handles rather than raw tokens in application tables.
4. **Browser Session Isolation (Req C)**
   - `create_isolated_browser_context` provisions ephemeral per-task contexts with `share_cookies=False`, `share_local_storage=False`, and `allow_file_access=False`.
5. **XSS-Safe Frontend Rendering**
   - `frontend/app.js` uses `document.createElement` and `.textContent` exclusively when rendering API data, preventing DOM XSS from untrusted job descriptions or email snippets.
6. **Container & Supply-Chain Security (Req K)**
   - `ops/Dockerfile` runs as non-root user `careerpilot`.
   - `.github/workflows/ci-cd.yml` runs `pip-audit`, `gitleaks`, and `trivy` before staging/production promotion.
