# Jobs-Ledger-AI — Autonomous Career Management & Governance Platform

Full-stack implementation of the CareerPilot AI Master Requirements (A–M):

- **Backend**: Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic v2, ReportLab/PyPDF/python-docx
- **Frontend**: Accessible, responsive HTML/CSS/JS console served from `/`
- **Operations**: Multi-environment Docker Compose (`development`, `staging`, `production`), non-root Dockerfile, GitHub Actions CI/CD with `pytest`, `pip-audit`, `gitleaks`, `trivy`, and automated rollback guard.

## Quick Start (Local Development)

```bash
cd backend
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://127.0.0.1:8000` in your browser.

## Running Tests

```bash
cd backend
.venv/bin/pytest -v
```

## Documentation
- [Requirement Traceability Matrix](docs/REQUIREMENT_TRACEABILITY_MATRIX.md)
- [Security Review](docs/SECURITY_REVIEW.md)
