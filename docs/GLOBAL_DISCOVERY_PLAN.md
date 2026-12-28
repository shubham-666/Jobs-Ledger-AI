# Global Job Discovery & Company Career Site Intelligence — Architecture & Migration Plan

## 1. Integration Strategy
Implemented as a dedicated modular package `backend/app/global_discovery/` inside the existing CareerPilot AI FastAPI modular monolith:
- Zero breaking changes to existing `/api/*` or `/api/v1/*` routes, tables, or tests.
- New versioned API namespace: `/api/v2/discovery/*` (`backend/app/api/global_discovery_routes.py`).
- Additive database tables (no destructive alterations to existing 29 tables):
  - `global_job_sources`: Source permission registry (45+ India, Global, Professional, and ATS sources).
  - `discovered_companies`: Verified company domains, career page URLs, detected ATS provider, board identifier, health, last checked timestamp.
  - `normalized_global_jobs`: Unified schema with canonical employer URL, `published_at` (nullable — never fabricated), `first_seen_at`, `last_verified_at`, salary/currency, country/remote, sponsorship + confidence, authenticity score, `dedup_key`.
  - `discovery_sync_runs`: Incremental sync cursors, fetched counts, unique counts, latency, errors.
  - `discovery_dead_letters`: Failed fetch payloads after retry exhaustion for manual replay.

## 2. Connector Inventory
- **Live Public APIs (no key required)**: Remotive, Arbeitnow.
- **Official Key-Authenticated APIs**: Adzuna, Jooble, Careerjet, Reed, USAJOBS, EURES (status `permission_pending` / `auth_required` until env credentials are configured).
- **Official ATS Adapters (15)**:
  - Public JSON/XML/RSS feeds: Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Personio, Teamtailor, Breezy HR, Rippling.
  - Enterprise/Portal Tenant Detectors + Authorized Feed Parsers: Workday, iCIMS, SAP SuccessFactors, Oracle Taleo, Cornerstone.
- **India Portals (12 — Partner/Human-Assisted Handoff Only)**: Naukri, Foundit, Instahyre, Hirist, Cutshort, IIMJobs, Internshala, Freshersworld, TimesJobs, Shine, Apna, National Career Service.
- **Global & Professional Platforms (10 — Partner/Human-Assisted Handoff Only)**: Wellfound, Y Combinator Work at a Startup, Dice, SEEK, Jora, JobStreet, Bayt, GulfTalent, LinkedIn, Indeed.

## 3. Compliance Principle
- Unknown sources default to `PERMISSION_UNKNOWN` and cannot be scraped or auto-submitted.
- `AUTOMATION_PROHIBITED`, `HUMAN_ASSISTED_ONLY`, and `AUTHORIZED_PARTNER_ONLY` (without authorized token) block automated collection and browser submission, providing compliant search handoff links instead.
- No CAPTCHA bypassing, no undocumented scraping, no fabricated posting dates.
