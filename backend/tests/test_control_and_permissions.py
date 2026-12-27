from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest

from app.services import control_plane, durable_workflow


def test_central_control_lifecycle_and_kill_switch(db_session):
    # Start all agents
    res = control_plane.start_all_agents(db_session)
    assert res["global_status"] == "running"
    assert len(res["started_agents"]) == 4

    # Create an active workflow
    wf, created = durable_workflow.start_workflow(
        db_session, "job_application", "application_agent", "idem-ctrl-1"
    )
    assert created and wf.status == "running"

    # Pause & Resume
    assert control_plane.pause_all_agents(db_session)["global_status"] == "paused"
    db_session.refresh(wf)
    assert wf.status == "paused"

    assert control_plane.resume_all_agents(db_session)["global_status"] == "running"
    db_session.refresh(wf)
    assert wf.status == "running"

    # Stop all safely reconciles active workflows and blocks new external side effects
    stop_res = control_plane.stop_all_agents(db_session)
    assert stop_res["global_status"] == "stopped"
    assert wf.id in stop_res["reconciled_workflows"]

    with pytest.raises(PermissionError):
        control_plane.assert_can_execute_external_side_effect(db_session, "application_agent")

    # Emergency kill switch blocks start until reset
    control_plane.trigger_emergency_kill_switch(db_session, reason="Test emergency")
    with pytest.raises(ValueError, match="kill switch"):
        control_plane.start_all_agents(db_session)

    control_plane.reset_kill_switch(db_session)
    assert control_plane.start_all_agents(db_session)["global_status"] == "running"


def test_individual_agent_toggle_blocks_disabled_agent(db_session):
    control_plane.start_all_agents(db_session)
    control_plane.set_agent_enabled(db_session, "agent-apply", False)
    with pytest.raises(PermissionError):
        control_plane.assert_can_execute_external_side_effect(db_session, "application_agent")


def test_permission_modes_and_mandatory_human_approval(db_session):
    # Manual mode requires approval for job_discovery
    control_plane.set_permission_mode(db_session, "manual")
    assert control_plane.evaluate_action_permission(db_session, "job_discovery")["decision"] == "require_approval"

    # Supervised mode auto-executes job_discovery, but requires approval for application_submission
    control_plane.set_permission_mode(db_session, "supervised")
    assert control_plane.evaluate_action_permission(db_session, "job_discovery")["decision"] == "auto"
    assert control_plane.evaluate_action_permission(db_session, "application_submission")["decision"] == "require_approval"

    # Autonomous mode still requires human approval for legal_declarations & uncertain facts
    control_plane.set_permission_mode(db_session, "autonomous")
    assert control_plane.evaluate_action_permission(db_session, "application_submission")["decision"] == "auto"
    assert control_plane.evaluate_action_permission(db_session, "legal_declarations")["decision"] == "require_approval"
    assert (
        control_plane.evaluate_action_permission(
            db_session, "application_submission", {"uncertain_candidate_facts": True}
        )["decision"]
        == "require_approval"
    )


def test_approval_payload_binding_and_expiration(db_session):
    payload = {"job_id": "job-1", "salary": 150000}
    req = control_plane.create_approval_request(
        db_session, "application_submission", "application_agent", "job-1", payload, "Submit app"
    )
    control_plane.decide_approval_request(db_session, req.id, approve=True)

    # Exact payload succeeds
    assert control_plane.verify_approval_for_execution(db_session, req.id, payload) is True
    # Tampered payload fails
    assert control_plane.verify_approval_for_execution(db_session, req.id, {"job_id": "job-1", "salary": 999999}) is False

    # Expired approval fails
    req_exp = control_plane.create_approval_request(
        db_session, "email_sending", "recruiter_outreach_agent", "rec-1", payload, "Send email", ttl_hours=-1
    )
    with pytest.raises(ValueError, match="expired"):
        control_plane.decide_approval_request(db_session, req_exp.id, approve=True)
