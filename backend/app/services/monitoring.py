from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import check_db_health, create_database_backup, test_restore_database
from app.models.entities import IncidentLog, WorkflowRun

_PERF_METRICS: dict[str, list[float]] = {"request_latencies_ms": [], "errors": []}


def record_request_latency(ms: float) -> None:
    arr = _PERF_METRICS["request_latencies_ms"]
    arr.append(ms)
    if len(arr) > 500:
        del arr[: len(arr) - 500]


def record_error_event() -> None:
    _PERF_METRICS["errors"].append(1.0)


def get_health_status() -> dict[str, Any]:
    settings = get_settings()
    db_ok = check_db_health()
    return {
        "status": "healthy" if db_ok else "degraded",
        "environment": settings.environment,
        "version": settings.app_version,
        "database": "ok" if db_ok else "unreachable",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def get_performance_metrics(db: Session) -> dict[str, Any]:
    latencies = _PERF_METRICS["request_latencies_ms"]
    avg_ms = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
    p95_ms = round(sorted(latencies)[int(len(latencies) * 0.95)], 2) if latencies else 0.0
    open_incidents = db.query(IncidentLog).filter(IncidentLog.status != "resolved").count()
    failed_workflows = db.query(WorkflowRun).filter(WorkflowRun.status == "failed").count()
    return {
        "avg_latency_ms": avg_ms,
        "p95_latency_ms": p95_ms,
        "total_recorded_requests": len(latencies),
        "error_count": len(_PERF_METRICS["errors"]),
        "open_incidents": open_incidents,
        "failed_workflows": failed_workflows,
    }


def create_incident(db: Session, severity: str, component: str, summary: str) -> IncidentLog:
    inc = IncidentLog(severity=severity, component=component, summary=summary, status="open")
    db.add(inc)
    db.commit()
    db.refresh(inc)
    return inc


def resolve_incident(db: Session, incident_id: str) -> IncidentLog:
    inc = db.query(IncidentLog).filter(IncidentLog.id == incident_id).first()
    if not inc:
        raise ValueError("Incident not found")
    inc.status = "resolved"
    inc.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(inc)
    return inc


def run_backup_and_restore_check() -> dict[str, Any]:
    backup = create_database_backup()
    restore = test_restore_database(backup["backup_path"])
    return {"backup": backup, "restore_test": restore}
