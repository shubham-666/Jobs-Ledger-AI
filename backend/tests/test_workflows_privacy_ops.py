from __future__ import annotations

from app.services import (
    control_plane,
    durable_workflow,
    monitoring,
    notifications,
    privacy_control,
)


def test_durable_workflow_retries_dlq_recovery_and_idempotency(db_session):
    control_plane.start_all_agents(db_session)

    wf1, created1 = durable_workflow.start_workflow(
        db_session, "apply_flow", "application_agent", "idem-wf-1", max_retries=1
    )
    wf2, created2 = durable_workflow.start_workflow(
        db_session, "apply_flow", "application_agent", "idem-wf-1", max_retries=1
    )
    assert created1 is True and created2 is False and wf1.id == wf2.id

    def rate_limited(_):
        raise durable_workflow.ProviderRateLimitError("429 Too Many Requests", retry_after_seconds=12.0)

    r1 = durable_workflow.execute_external_activity(db_session, wf1.id, "submit", rate_limited, {"x": 1})
    assert r1["status"] == "retry_scheduled"
    assert r1["backoff_seconds"] >= 12.0

    r2 = durable_workflow.execute_external_activity(db_session, wf1.id, "submit", rate_limited, {"x": 1})
    assert r2["status"] == "dead_lettered"

    # Manual recovery resolves DLQ
    recovered = durable_workflow.manual_recover_workflow(db_session, wf1.id, "Resolved after rate limit", mark_completed=True)
    assert recovered.status == "completed"

    # Crash / graceful shutdown recovery
    wf_active, _ = durable_workflow.start_workflow(db_session, "discover", "job_discovery_agent", "idem-wf-2")
    paused = durable_workflow.graceful_shutdown_workflows(db_session)
    assert wf_active.id in paused
    resumed = durable_workflow.recover_interrupted_workflows(db_session)
    assert wf_active.id in resumed


def test_privacy_controls_notifications_and_backup_restore(db_session):
    # Export & retention
    exported = privacy_control.export_personal_data(db_session)
    assert exported["candidate"]["full_name"] == "Alex Morgan"

    policy = privacy_control.update_retention_policy(db_session, personal_data_days=30, backup_retention_days=7)
    assert policy.personal_data_days == 30

    # Notification preference suppression
    notifications.set_notification_preference(db_session, "new_high_match", enabled=False)
    assert notifications.emit_notification(db_session, "new_high_match", "Test", "Suppressed") is None
    assert notifications.emit_notification(db_session, "security_event", "Sec", "Allowed") is not None

    # DB Backup & Restore Integrity Test
    ops_res = monitoring.run_backup_and_restore_check()
    assert ops_res["backup"]["verified"] is True
    assert ops_res["restore_test"]["integrity_ok"] is True

    # Account deletion
    del_res = privacy_control.delete_account_and_data(db_session)
    assert del_res["account_deleted"] is True
    assert del_res["tokens_revoked"] is True


def test_api_smoke_endpoints(client):
    assert client.get("/api/ops/health").status_code == 200
    assert client.get("/api/control/overview").status_code == 200
    assert client.get("/api/permissions/matrix").status_code == 200
    assert client.get("/api/costs/dashboard").status_code == 200
