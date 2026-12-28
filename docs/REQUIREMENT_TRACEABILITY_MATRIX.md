# CareerPilot AI v2.0 — Audited Requirement Traceability Matrix (Section 29)

Status legend: `VERIFIED` (implemented & tested), `IMPLEMENTED` (code ready, live external host/creds needed), `BLOCKED` (awaiting user credentials/decision).

| Req ID | Description | Priority | Status | Source Files | Test References | External Dependencies / Remaining Action |
|---|---|---|---|---|---|---|
| **CP-01** | Modular Monolith, ADRs, PostgreSQL + Alembic Migrations | P0 | **VERIFIED** | `docs/adr/*.md`, `backend/alembic/*` | `alembic upgrade head` (exit 0) | Set `CAREERPILOT_DATABASE_URL` in Vercel `jobs-ledger-ai-api` to switch off `/tmp` SQLite |
| **CP-02** | Candidate Profile Editor & Resume Auto-Extractor (`user_unverified` facts) | P0 | **VERIFIED** | `backend/app/services/resume_autofill.py`, `backend/app/services/candidate_facts.py`, `frontend-next/src/app/page.tsx` | `test_01_candidate_facts_cannot_be_fabricated`, `test_resume_autofill_extracts_and_records_unverified_facts` | None |
| **CP-03** | Live 5-Source Job Discovery (55+ jobs) & Source Compliance Registry | P0 | **VERIFIED** | `backend/app/services/live_job_discovery.py`, `backend/app/services/seed.py` | `test_strip_html_double_unescape_and_seed_defaults`, live API (`55` jobs) | LinkedIn/Naukri/Indeed/Wellfound provided as compliant 24h search links |
| **CP-04** | Job Matching Engine (80% min) & Hard Eligibility Separation | P0 | **VERIFIED** | `backend/app/services/matching_and_eligibility.py` | `test_02_03_04_matching_80_threshold_eligibility_and_sponsorship` | None |
| **CP-05** | International Sponsorship (IN default) & Country Risk Snapshots | P0 | **VERIFIED** | `backend/app/services/matching_and_eligibility.py`, `backend/app/services/seed.py` | `test_02_03_04_matching_80_threshold_eligibility_and_sponsorship` | None |
| **CP-06** | Resume QA (PDF/DOCX/TXT extraction, skill parse, injection check) | P0 | **VERIFIED** | `backend/app/services/document_qa.py`, `backend/app/api/routes.py` | `test_document_qa_pdf_and_docx_and_application_validation` | S3 bucket creds for persistent cloud file storage |
| **CP-07** | Application Validation, Auto-Fill Packets & Worker Result Callback | P0 | **VERIFIED** | `backend/app/services/application_validator.py`, `backend/app/api/routes.py` | `test_profile_and_auto_prepare_and_worker_report_endpoints` | None |
| **CP-08** | Playwright Browser Auto-Apply Worker (dry-run / interactive / submit) | P0 | **IMPLEMENTED** | `backend/app/workers/browser_apply_worker.py` | Worker API callback tested | Must run on Windows 11 PC or persistent Docker worker (Vercel cannot run Chromium) |
| **CP-09** | Gmail OAuth, Thread Tracking, Bounce/Opt-Out & Quota Handling | P0 | **VERIFIED** | `backend/app/services/email_intelligence.py` | `test_email_intelligence_classification_opt_out_and_quotas` | Live Gmail OAuth client ID/secret for real sending |
| **CP-10** | Interview & Offer Pipeline (unique calendar UID constraint) | P1 | **VERIFIED** | `backend/app/services/interview_and_compliance.py` | `test_17_specialized_agents_and_compliance_registry` | None |
| **CP-11** | 17 Specialized Agents (typed I/O & least-privilege tools) | P0 | **VERIFIED** | `backend/app/services/agents_registry.py` | `test_17_specialized_agents_and_compliance_registry` | Live LLM API key for live model inference |
| **CP-12** | Prompt-Injection Defence, Allowlist, Secret Redaction & Isolation | P0 | **VERIFIED** | `backend/app/services/security_defence.py` | `test_security_and_costs.py` (all passed) | None |
| **CP-13** | Central Control, Kill Switch, 3 Modes & Payload-Bound Approvals | P0 | **VERIFIED** | `backend/app/services/control_plane.py` | `test_control_and_permissions.py` (all passed) | None |
| **CP-14** | Durable Workflows, Checkpoints, Backoff, DLQ & Crash Recovery | P0 | **VERIFIED** | `backend/app/services/durable_workflow.py` | `test_durable_workflow_retries_dlq_recovery_and_idempotency` | None |
| **CP-15** | Multi-Tenant Auth, JWT Sessions & Logout-All | P0 | **VERIFIED** | `backend/app/services/auth_service.py` | `test_07_12_16_captcha_tenant_isolation_and_invalid_docs` | Set `CAREERPILOT_JWT_SECRET` in Vercel prod |
| **CP-16** | Cost & Budget Guard + Auto-Pause | P0 | **VERIFIED** | `backend/app/services/cost_manager.py` | `test_cost_tracking_and_auto_pause_on_budget_threshold` | None |
| **CP-17** | Privacy Controls (Export, Delete Resumes, Revoke Integrations) | P0 | **VERIFIED** | `backend/app/services/privacy_control.py`, `frontend-next/src/app/page.tsx` | `test_privacy_controls_notifications_and_backup_restore` | None |
| **CP-18** | Redesigned Next.js 18-View UI, CI/CD, Docker & Vercel Deploy | P0 | **VERIFIED** | `frontend-next/src/app/*`, `.github/workflows/ci-cd.yml`, `ops/*` | `npm run build` + live browser verification | None |
