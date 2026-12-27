# ADR-002: Modular Monolith with PostgreSQL, Alembic, and S3-Compatible Storage

## Status
Accepted

## Context
Early-stage microservices add operational overhead without measured scaling bottlenecks.

## Decision
- Deploy a **modular monolith** (FastAPI API + separate background worker process) backed by **PostgreSQL** as the authoritative persistent store and **Alembic** for versioned schema migrations.
- Use **S3-compatible object storage** (with local filesystem adapter in development) for original resumes, generated PDF/DOCX versions, and pre-submission snapshots.
- Emit **structured JSON logs** and **OpenTelemetry-compatible** trace/latency metrics.

## Consequences
- Strong transactional integrity via PostgreSQL foreign keys, unique constraints, and idempotency keys.
- Clean module boundaries allow extracting high-load workers (e.g., Playwright browser runner) without rewriting domain logic.
