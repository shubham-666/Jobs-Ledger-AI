from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.models.entities import DeadLetterItem, WorkflowCheckpoint, WorkflowRun
from app.services.control_plane import assert_can_execute_external_side_effect
from app.services.notifications import emit_notification
from app.services.security_defence import record_audit_log


class ProviderRateLimitError(RuntimeError):
    def __init__(self, message: str, retry_after_seconds: float = 5.0):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class UncertainExternalOutcomeError(RuntimeError):
    pass


def compute_backoff_seconds(retry_count: int, base_seconds: float = 1.0, provider_retry_after: float | None = None) -> float:
    exp = base_seconds * (2 ** max(0, retry_count - 1))
    capped = min(exp, 60.0)
    if provider_retry_after is not None:
        return max(capped, provider_retry_after)
    return capped


def start_workflow(
    db: Session,
    workflow_type: str,
    agent_name: str,
    idempotency_key: str,
    initial_state: dict[str, Any] | None = None,
    max_retries: int = 3,
    scheduled_for: datetime | None = None,
) -> tuple[WorkflowRun, bool]:
    """Idempotently create or return an existing workflow run."""
    existing = db.query(WorkflowRun).filter(WorkflowRun.idempotency_key == idempotency_key).first()
    if existing:
        return existing, False

    wf = WorkflowRun(
        workflow_type=workflow_type,
        agent_name=agent_name,
        idempotency_key=idempotency_key,
        status="pending" if scheduled_for else "running",
        current_step="init",
        max_retries=max_retries,
        state_json=initial_state or {},
        scheduled_for=scheduled_for,
    )
    db.add(wf)
    db.commit()
    db.refresh(wf)
    save_checkpoint(db, wf.id, "init", wf.state_json)
    return wf, True


def save_checkpoint(db: Session, workflow_id: str, step_name: str, state_snapshot: dict[str, Any]) -> WorkflowCheckpoint:
    last = (
        db.query(WorkflowCheckpoint)
        .filter(WorkflowCheckpoint.workflow_id == workflow_id)
        .order_by(WorkflowCheckpoint.sequence_num.desc())
        .first()
    )
    seq = (last.sequence_num + 1) if last else 1
    cp = WorkflowCheckpoint(
        workflow_id=workflow_id,
        step_name=step_name,
        sequence_num=seq,
        state_snapshot=state_snapshot,
    )
    db.add(cp)
    wf = db.query(WorkflowRun).filter(WorkflowRun.id == workflow_id).first()
    if wf:
        wf.current_step = step_name
        wf.state_json = state_snapshot
    db.commit()
    db.refresh(cp)
    return cp


def execute_external_activity(
    db: Session,
    workflow_id: str,
    activity_name: str,
    activity_fn: Callable[[dict[str, Any]], dict[str, Any]],
    payload: dict[str, Any],
    base_backoff_seconds: float = 1.0,
) -> dict[str, Any]:
    """Execute an external side-effect activity separated from deterministic workflow orchestration."""
    wf = db.query(WorkflowRun).filter(WorkflowRun.id == workflow_id).first()
    if not wf:
        raise ValueError("Workflow not found")
    if wf.status in ("cancelled", "completed"):
        return {"status": wf.status, "skipped": True}

    # Gate on control plane before any external side effect
    assert_can_execute_external_side_effect(db, wf.agent_name)

    try:
        result = activity_fn(payload)
        new_state = {**wf.state_json, activity_name: result}
        save_checkpoint(db, wf.id, f"completed:{activity_name}", new_state)
        return {"status": "ok", "result": result}
    except UncertainExternalOutcomeError as exc:
        wf.status = "needs_reconciliation"
        wf.error_message = str(exc)
        db.commit()
        record_audit_log(db, wf.agent_name, f"activity:{activity_name}", "workflow", wf.id, {"outcome": "needs_reconciliation"}, outcome="failed")
        return {"status": "needs_reconciliation", "error": str(exc)}
    except ProviderRateLimitError as exc:
        wf.retry_count += 1
        backoff = compute_backoff_seconds(wf.retry_count, base_backoff_seconds, exc.retry_after_seconds)
        wf.error_message = f"Provider rate limit: {exc}. Backoff={backoff}s"
        if wf.retry_count > wf.max_retries:
            return _move_to_dlq(db, wf, activity_name, payload, str(exc))
        db.commit()
        return {"status": "retry_scheduled", "retry_count": wf.retry_count, "backoff_seconds": backoff}
    except Exception as exc:
        wf.retry_count += 1
        backoff = compute_backoff_seconds(wf.retry_count, base_backoff_seconds)
        wf.error_message = str(exc)
        if wf.retry_count > wf.max_retries:
            return _move_to_dlq(db, wf, activity_name, payload, str(exc))
        db.commit()
        return {"status": "retry_scheduled", "retry_count": wf.retry_count, "backoff_seconds": backoff}


def _move_to_dlq(db: Session, wf: WorkflowRun, activity_name: str, payload: dict[str, Any], error_message: str) -> dict[str, Any]:
    wf.status = "failed"
    dlq = DeadLetterItem(
        workflow_id=wf.id,
        activity_name=activity_name,
        payload_json=payload,
        error_message=error_message,
        retry_count=wf.retry_count,
    )
    db.add(dlq)
    db.commit()
    emit_notification(
        db,
        event_type="cloud_failure",
        title="Workflow Moved to Dead-Letter Queue",
        message=f"Workflow {wf.id} ({activity_name}) failed after {wf.retry_count} retries: {error_message}",
        severity="critical",
    )
    return {"status": "dead_lettered", "dlq_id": dlq.id, "error": error_message}


def cancel_workflow(db: Session, workflow_id: str, actor: str = "user") -> WorkflowRun:
    wf = db.query(WorkflowRun).filter(WorkflowRun.id == workflow_id).first()
    if not wf:
        raise ValueError("Workflow not found")
    wf.status = "cancelled"
    db.commit()
    db.refresh(wf)
    record_audit_log(db, actor, "workflow:cancel", "workflow", wf.id)
    return wf


def manual_recover_workflow(db: Session, workflow_id: str, resolution_note: str, mark_completed: bool = False) -> WorkflowRun:
    wf = db.query(WorkflowRun).filter(WorkflowRun.id == workflow_id).first()
    if not wf:
        raise ValueError("Workflow not found")
    wf.status = "completed" if mark_completed else "running"
    wf.retry_count = 0
    wf.error_message = None
    save_checkpoint(db, wf.id, "manual_recovery", {**wf.state_json, "recovery_note": resolution_note})
    for dlq in db.query(DeadLetterItem).filter(DeadLetterItem.workflow_id == wf.id, DeadLetterItem.resolved.is_(False)).all():
        dlq.resolved = True
    db.commit()
    db.refresh(wf)
    record_audit_log(db, "user", "workflow:manual_recover", "workflow", wf.id, {"note": resolution_note, "completed": mark_completed})
    return wf


def graceful_shutdown_workflows(db: Session) -> list[str]:
    """Pause active workflows cleanly with a checkpoint on SIGTERM / deployment."""
    paused_ids: list[str] = []
    for wf in db.query(WorkflowRun).filter(WorkflowRun.status == "running").all():
        save_checkpoint(db, wf.id, f"graceful_shutdown:{wf.current_step}", wf.state_json)
        wf.status = "paused"
        paused_ids.append(wf.id)
    db.commit()
    return paused_ids


def recover_interrupted_workflows(db: Session) -> list[str]:
    """Crash / post-deployment recovery: resume paused workflows from latest checkpoint, flag uncertain ones."""
    recovered: list[str] = []
    for wf in db.query(WorkflowRun).filter(WorkflowRun.status == "paused").all():
        latest_cp = (
            db.query(WorkflowCheckpoint)
            .filter(WorkflowCheckpoint.workflow_id == wf.id)
            .order_by(WorkflowCheckpoint.sequence_num.desc())
            .first()
        )
        if latest_cp:
            wf.state_json = latest_cp.state_snapshot
            wf.current_step = latest_cp.step_name
        wf.status = "running"
        recovered.append(wf.id)
    db.commit()
    return recovered
