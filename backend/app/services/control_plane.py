from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import (
    AgentConfig,
    ApprovalRequest,
    ControlState,
    PermissionRule,
    WorkflowRun,
)
from app.services.security_defence import record_audit_log


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def compute_payload_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def get_or_create_control_state(db: Session) -> ControlState:
    state = db.query(ControlState).filter(ControlState.id == 1).first()
    if not state:
        state = ControlState(id=1, global_status="stopped", emergency_kill_switch=False, permission_mode="supervised")
        db.add(state)
        db.commit()
        db.refresh(state)
    return state


def start_all_agents(db: Session, actor: str = "user") -> dict[str, Any]:
    state = get_or_create_control_state(db)
    if state.emergency_kill_switch:
        raise ValueError("Cannot start agents while emergency kill switch is active. Reset kill switch first.")
    state.global_status = "running"
    agents = db.query(AgentConfig).all()
    started = []
    for agent in agents:
        if agent.enabled:
            agent.status = "running"
            started.append(agent.name)
    db.commit()
    record_audit_log(db, actor, "control:start_all", "control_state", "1", {"started_agents": started})
    return {"global_status": state.global_status, "started_agents": started}


def pause_all_agents(db: Session, actor: str = "user") -> dict[str, Any]:
    state = get_or_create_control_state(db)
    state.global_status = "paused"
    for agent in db.query(AgentConfig).all():
        if agent.status == "running":
            agent.status = "paused"
    # Pause running workflows safely
    for wf in db.query(WorkflowRun).filter(WorkflowRun.status == "running").all():
        wf.status = "paused"
    db.commit()
    record_audit_log(db, actor, "control:pause_all", "control_state", "1")
    return {"global_status": state.global_status}


def resume_all_agents(db: Session, actor: str = "user") -> dict[str, Any]:
    state = get_or_create_control_state(db)
    if state.emergency_kill_switch:
        raise ValueError("Cannot resume while emergency kill switch is active.")
    state.global_status = "running"
    for agent in db.query(AgentConfig).all():
        if agent.enabled and agent.status == "paused":
            agent.status = "running"
    for wf in db.query(WorkflowRun).filter(WorkflowRun.status == "paused").all():
        wf.status = "running"
    db.commit()
    record_audit_log(db, actor, "control:resume_all", "control_state", "1")
    return {"global_status": state.global_status}


def stop_all_agents(db: Session, actor: str = "user") -> dict[str, Any]:
    """Stop all agents, prevent new external side effects, and safely reconcile already-running operations."""
    state = get_or_create_control_state(db)
    state.global_status = "stopped"
    for agent in db.query(AgentConfig).all():
        agent.status = "stopped"

    reconciled_ids: list[str] = []
    for wf in db.query(WorkflowRun).filter(WorkflowRun.status == "running").all():
        wf.status = "needs_reconciliation"
        wf.error_message = "Stopped during active execution; requires safe reconciliation before retry."
        reconciled_ids.append(wf.id)

    db.commit()
    record_audit_log(
        db, actor, "control:stop_all", "control_state", "1", {"reconciled_workflows": reconciled_ids}
    )
    return {"global_status": state.global_status, "reconciled_workflows": reconciled_ids}


def trigger_emergency_kill_switch(db: Session, actor: str = "user", reason: str = "Manual kill switch") -> dict[str, Any]:
    state = get_or_create_control_state(db)
    state.emergency_kill_switch = True
    state.global_status = "killed"
    for agent in db.query(AgentConfig).all():
        agent.status = "stopped"
    reconciled = []
    for wf in db.query(WorkflowRun).filter(WorkflowRun.status.in_(["running", "waiting_approval"])).all():
        wf.status = "needs_reconciliation"
        wf.error_message = f"Emergency kill switch triggered: {reason}"
        reconciled.append(wf.id)
    db.commit()
    record_audit_log(
        db,
        actor,
        "control:emergency_kill_switch",
        "control_state",
        "1",
        {"reason": reason, "reconciled_workflows": reconciled},
        outcome="success",
    )
    return {"global_status": "killed", "emergency_kill_switch": True, "reconciled_workflows": reconciled}


def reset_kill_switch(db: Session, actor: str = "user") -> dict[str, Any]:
    state = get_or_create_control_state(db)
    state.emergency_kill_switch = False
    state.global_status = "stopped"
    db.commit()
    record_audit_log(db, actor, "control:reset_kill_switch", "control_state", "1")
    return {"global_status": state.global_status, "emergency_kill_switch": False}


def set_agent_enabled(db: Session, agent_id: str, enabled: bool, actor: str = "user") -> AgentConfig:
    agent = db.query(AgentConfig).filter(AgentConfig.id == agent_id).first()
    if not agent:
        raise ValueError(f"Agent '{agent_id}' not found")
    agent.enabled = enabled
    if not enabled:
        agent.status = "stopped"
    db.commit()
    db.refresh(agent)
    record_audit_log(db, actor, "agent:toggle", "agent", agent.id, {"enabled": enabled})
    return agent


def set_permission_mode(db: Session, mode: str, actor: str = "user") -> ControlState:
    if mode not in ("manual", "supervised", "autonomous"):
        raise ValueError(f"Invalid permission mode: {mode}")
    state = get_or_create_control_state(db)
    state.permission_mode = mode
    db.commit()
    db.refresh(state)
    record_audit_log(db, actor, "control:set_permission_mode", "control_state", "1", {"mode": mode})
    return state


def assert_can_execute_external_side_effect(db: Session, agent_name: str) -> None:
    """Gatekeeper called before any external side effect."""
    state = get_or_create_control_state(db)
    if state.emergency_kill_switch or state.global_status in ("stopped", "paused", "killed"):
        raise PermissionError(
            f"External side effect blocked: global automation status is '{state.global_status}' (kill_switch={state.emergency_kill_switch})."
        )
    agent = db.query(AgentConfig).filter(AgentConfig.name == agent_name).first()
    if not agent or not agent.enabled or agent.status != "running":
        raise PermissionError(f"External side effect blocked: agent '{agent_name}' is not running/enabled.")


def evaluate_action_permission(
    db: Session,
    action_type: str,
    context_flags: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Evaluate whether an action can auto-execute or requires human approval under the active permission mode."""
    state = get_or_create_control_state(db)
    rule = db.query(PermissionRule).filter(PermissionRule.action_type == action_type).first()
    if not rule:
        return {"decision": "require_approval", "reason": f"No explicit rule for '{action_type}'; defaulting to approval."}

    flags = context_flags or {}
    if (
        rule.always_require_human_approval
        or flags.get("sensitive_legal_commitment")
        or flags.get("uncertain_candidate_facts")
        or flags.get("identity_verification")
        or flags.get("security_challenge")
    ):
        return {
            "decision": "require_approval",
            "reason": "Mandatory human approval required for legal commitments, uncertain facts, identity verification, or security challenges.",
            "mode": state.permission_mode,
        }

    policy_map = {
        "manual": rule.manual_policy,
        "supervised": rule.supervised_policy,
        "autonomous": rule.autonomous_policy,
    }
    decision = policy_map.get(state.permission_mode, "require_approval")
    return {"decision": decision, "mode": state.permission_mode, "action_type": action_type}


def create_approval_request(
    db: Session,
    action_type: str,
    agent_name: str,
    target_entity: str,
    payload: dict[str, Any],
    reason: str,
    ttl_hours: int | None = None,
) -> ApprovalRequest:
    settings = get_settings()
    ttl = ttl_hours if ttl_hours is not None else settings.approval_ttl_hours
    payload_hash = compute_payload_hash(payload)
    req = ApprovalRequest(
        action_type=action_type,
        agent_name=agent_name,
        target_entity=target_entity,
        payload_json=payload,
        payload_hash=payload_hash,
        reason=reason,
        status="pending",
        expires_at=_utcnow() + timedelta(hours=ttl),
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    record_audit_log(
        db,
        actor=agent_name,
        action="approval:requested",
        resource_type="approval_request",
        resource_id=req.id,
        details={"action_type": action_type, "payload_hash": payload_hash},
    )
    return req


def decide_approval_request(
    db: Session,
    approval_id: str,
    approve: bool,
    decided_by: str = "user",
    note: str = "",
) -> ApprovalRequest:
    req = db.query(ApprovalRequest).filter(ApprovalRequest.id == approval_id).first()
    if not req:
        raise ValueError("Approval request not found")
    if req.status != "pending":
        raise ValueError(f"Approval request is already '{req.status}'")
    now = _utcnow()
    if req.expires_at:
        exp = req.expires_at if req.expires_at.tzinfo else req.expires_at.replace(tzinfo=timezone.utc)
        if now > exp:
            req.status = "expired"
            db.commit()
            raise ValueError("Approval request has expired")

    req.status = "approved" if approve else "rejected"
    req.decided_by = decided_by
    req.decided_at = now
    req.decision_note = note
    db.commit()
    db.refresh(req)
    record_audit_log(
        db,
        actor=decided_by,
        action=f"approval:{req.status}",
        resource_type="approval_request",
        resource_id=req.id,
        details={"payload_hash": req.payload_hash, "note": note},
    )
    return req


def verify_approval_for_execution(db: Session, approval_id: str, payload: dict[str, Any]) -> bool:
    """Verify an approval is valid, not expired, and matches the exact payload hash."""
    req = db.query(ApprovalRequest).filter(ApprovalRequest.id == approval_id).first()
    if not req or req.status != "approved":
        return False
    now = _utcnow()
    if req.expires_at:
        exp = req.expires_at if req.expires_at.tzinfo else req.expires_at.replace(tzinfo=timezone.utc)
        if now > exp:
            req.status = "expired"
            db.commit()
            return False
    return req.payload_hash == compute_payload_hash(payload)


def get_control_overview(db: Session) -> dict[str, Any]:
    state = get_or_create_control_state(db)
    agents = db.query(AgentConfig).all()
    active_workflows = db.query(WorkflowRun).filter(WorkflowRun.status.in_(["running", "waiting_approval", "paused"])).all()
    pending_approvals = db.query(ApprovalRequest).filter(ApprovalRequest.status == "pending").all()
    failed_tasks = db.query(WorkflowRun).filter(WorkflowRun.status.in_(["failed", "needs_reconciliation"])).all()
    scheduled_tasks = db.query(WorkflowRun).filter(WorkflowRun.scheduled_for.isnot(None), WorkflowRun.status == "pending").all()

    return {
        "control_state": {
            "global_status": state.global_status,
            "emergency_kill_switch": state.emergency_kill_switch,
            "permission_mode": state.permission_mode,
        },
        "agents": [
            {
                "id": a.id,
                "name": a.name,
                "role": a.role,
                "enabled": a.enabled,
                "status": a.status,
                "allowed_tools": a.allowed_tools,
                "spend_usd": a.spend_usd,
                "budget_limit_usd": a.budget_limit_usd,
                "tokens_used": a.tokens_used,
                "token_limit": a.token_limit,
            }
            for a in agents
        ],
        "counts": {
            "active_workflows": len(active_workflows),
            "pending_approvals": len(pending_approvals),
            "failed_tasks": len(failed_tasks),
            "scheduled_tasks": len(scheduled_tasks),
        },
        "active_workflows": [{"id": w.id, "type": w.workflow_type, "agent": w.agent_name, "status": w.status, "step": w.current_step} for w in active_workflows],
        "pending_approvals": [
            {
                "id": p.id,
                "action_type": p.action_type,
                "agent_name": p.agent_name,
                "target_entity": p.target_entity,
                "payload_hash": p.payload_hash,
                "reason": p.reason,
                "expires_at": p.expires_at.isoformat() if p.expires_at else None,
            }
            for p in pending_approvals
        ],
        "failed_tasks": [{"id": f.id, "type": f.workflow_type, "status": f.status, "error": f.error_message} for f in failed_tasks],
        "scheduled_tasks": [
            {"id": s.id, "type": s.workflow_type, "scheduled_for": s.scheduled_for.isoformat() if s.scheduled_for else None}
            for s in scheduled_tasks
        ],
    }
