from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.entities import (
    ApplicationRecord,
    CandidateProfile,
    DocumentVersion,
    EmailThread,
    IncidentLog,
    JobPosting,
    Notification,
    NotificationPreference,
    PermissionRule,
    WorkflowRun,
)
from app.services import (
    application_validator,
    autonomous_engine,
    control_plane,
    cost_manager,
    document_qa,
    durable_workflow,
    email_intelligence,
    job_quality,
    live_job_discovery,
    monitoring,
    notifications,
    privacy_control,
    resume_autofill,
    security_defence,
)

router = APIRouter(prefix="/api")


# --- Schemas ---
class ModeUpdate(BaseModel):
    mode: str


class AgentToggle(BaseModel):
    enabled: bool


class ApprovalCreate(BaseModel):
    action_type: str
    agent_name: str
    target_entity: str
    payload: dict[str, Any]
    reason: str
    ttl_hours: int | None = 24


class ApprovalDecision(BaseModel):
    approve: bool
    note: str = ""


class SecurityScanInput(BaseModel):
    raw_text: str
    source_type: str
    source_url: str | None = None


class BudgetUpdate(BaseModel):
    daily_budget_usd: float | None = None
    monthly_budget_usd: float | None = None
    token_limit_daily: int | None = None
    alert_threshold_pct: float | None = None
    auto_pause_on_threshold: bool | None = None


class UsageRecordInput(BaseModel):
    agent_name: str
    category: str
    cost_usd: float
    model_name: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    units: float = 0.0


class JobAnalyzeInput(BaseModel):
    title: str
    company: str
    application_url: str
    description: str
    company_website: str | None = None
    location: str = "Remote"
    salary_min: float | None = None
    salary_max: float | None = None
    expires_at: datetime | None = None
    url_status_code: int = 200


class DocumentGenerateInput(BaseModel):
    candidate_id: str = "default-candidate"
    doc_type: str = "resume"
    format: str = "pdf"
    sections: dict[str, str]
    is_original: bool = False


class ApplicationSubmitInput(BaseModel):
    agent_name: str = "application_agent"
    job_id: str
    candidate_id: str = "default-candidate"
    resume_version_id: str
    form_answers: dict[str, Any]
    expected_employer: str
    expected_position: str
    expected_url: str
    idempotency_key: str
    approval_id: str | None = None
    simulated_outcome: str = "confirmed"


class GmailConnectInput(BaseModel):
    account_email: str
    token_ref: str = "oauth-ref-placeholder"


class EmailSendInput(BaseModel):
    recipient_email: str
    subject: str
    body: str
    thread_id: str | None = None


class EmailReplyInput(BaseModel):
    external_thread_id: str
    reply_body: str
    subject: str = ""


class RetentionUpdate(BaseModel):
    personal_data_days: int | None = None
    audit_log_days: int | None = None
    backup_retention_days: int | None = None


class NotificationPrefUpdate(BaseModel):
    enabled: bool
    channel: str = "in_app"


class IncidentCreate(BaseModel):
    severity: str
    component: str
    summary: str


# --- A & B: Central Automation Control & Permission Modes ---
@router.get("/control/overview")
def api_control_overview(db: Session = Depends(get_db)):
    return control_plane.get_control_overview(db)


@router.post("/control/start-all")
def api_start_all(db: Session = Depends(get_db)):
    try:
        return control_plane.start_all_agents(db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/control/pause-all")
def api_pause_all(db: Session = Depends(get_db)):
    return control_plane.pause_all_agents(db)


@router.post("/control/resume-all")
def api_resume_all(db: Session = Depends(get_db)):
    try:
        return control_plane.resume_all_agents(db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/control/stop-all")
def api_stop_all(db: Session = Depends(get_db)):
    return control_plane.stop_all_agents(db)


@router.post("/control/kill-switch")
def api_kill_switch(reason: str = "Emergency stop triggered", db: Session = Depends(get_db)):
    return control_plane.trigger_emergency_kill_switch(db, reason=reason)


@router.post("/control/reset-kill-switch")
def api_reset_kill_switch(db: Session = Depends(get_db)):
    return control_plane.reset_kill_switch(db)


@router.post("/control/agents/{agent_id}/toggle")
def api_toggle_agent(agent_id: str, body: AgentToggle, db: Session = Depends(get_db)):
    try:
        ag = control_plane.set_agent_enabled(db, agent_id, body.enabled)
        return {"id": ag.id, "name": ag.name, "enabled": ag.enabled, "status": ag.status}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/control/permission-mode")
def api_set_permission_mode(body: ModeUpdate, db: Session = Depends(get_db)):
    try:
        st = control_plane.set_permission_mode(db, body.mode)
        return {"permission_mode": st.permission_mode}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/permissions/matrix")
def api_permission_matrix(db: Session = Depends(get_db)):
    rules = db.query(PermissionRule).all()
    return [
        {
            "action_type": r.action_type,
            "manual_policy": r.manual_policy,
            "supervised_policy": r.supervised_policy,
            "autonomous_policy": r.autonomous_policy,
            "always_require_human_approval": r.always_require_human_approval,
            "description": r.description,
        }
        for r in rules
    ]


@router.post("/approvals")
def api_create_approval(body: ApprovalCreate, db: Session = Depends(get_db)):
    req = control_plane.create_approval_request(
        db,
        action_type=body.action_type,
        agent_name=body.agent_name,
        target_entity=body.target_entity,
        payload=body.payload,
        reason=body.reason,
        ttl_hours=body.ttl_hours,
    )
    notifications.emit_notification(
        db,
        event_type="pending_approval",
        title=f"Approval Needed: {body.action_type}",
        message=f"Agent {body.agent_name} requested approval for {body.target_entity}",
        severity="warning",
        metadata={"approval_id": req.id},
    )
    return {"id": req.id, "status": req.status, "payload_hash": req.payload_hash}


@router.post("/approvals/{approval_id}/decide")
def api_decide_approval(approval_id: str, body: ApprovalDecision, db: Session = Depends(get_db)):
    try:
        req = control_plane.decide_approval_request(db, approval_id, body.approve, note=body.note)
        return {"id": req.id, "status": req.status, "payload_hash": req.payload_hash}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- C: Security & Prompt Injection Defence ---
@router.post("/security/scan-untrusted")
def api_scan_untrusted(body: SecurityScanInput, db: Session = Depends(get_db)):
    res = security_defence.scan_and_wrap_untrusted_data(body.raw_text, body.source_type, body.source_url)
    if res.injection_detected:
        security_defence.record_audit_log(
            db, "security_guard", "security:injection_detected", body.source_type, body.source_url, {"patterns": res.matched_patterns}, outcome="blocked"
        )
        notifications.emit_notification(
            db,
            event_type="security_event",
            title="Prompt Injection Attempt Detected",
            message=f"Blocked/sanitized untrusted instructions in {body.source_type}",
            severity="critical",
        )
    return res.model_dump()


# --- D: Cost & Resource Management ---
@router.get("/costs/dashboard")
def api_cost_dashboard(db: Session = Depends(get_db)):
    return cost_manager.get_usage_dashboard(db)


@router.put("/costs/budget")
def api_update_budget(body: BudgetUpdate, db: Session = Depends(get_db)):
    cfg = cost_manager.update_budget_config(
        db,
        daily_budget_usd=body.daily_budget_usd,
        monthly_budget_usd=body.monthly_budget_usd,
        token_limit_daily=body.token_limit_daily,
        alert_threshold_pct=body.alert_threshold_pct,
        auto_pause_on_threshold=body.auto_pause_on_threshold,
    )
    return {
        "daily_budget_usd": cfg.daily_budget_usd,
        "monthly_budget_usd": cfg.monthly_budget_usd,
        "token_limit_daily": cfg.token_limit_daily,
        "alert_threshold_pct": cfg.alert_threshold_pct,
        "auto_pause_on_threshold": cfg.auto_pause_on_threshold,
    }


@router.post("/costs/usage")
def api_record_usage(body: UsageRecordInput, db: Session = Depends(get_db)):
    return cost_manager.record_usage(
        db,
        agent_name=body.agent_name,
        category=body.category,
        cost_usd=body.cost_usd,
        model_name=body.model_name,
        tokens_in=body.tokens_in,
        tokens_out=body.tokens_out,
        units=body.units,
    )


# --- E: Job Quality & Fraud Detection ---
@router.post("/jobs/analyze")
def api_analyze_job(body: JobAnalyzeInput, db: Session = Depends(get_db)):
    job = job_quality.analyze_and_store_job(
        db,
        title=body.title,
        company=body.company,
        application_url=body.application_url,
        description=body.description,
        company_website=body.company_website,
        location=body.location,
        salary_min=body.salary_min,
        salary_max=body.salary_max,
        expires_at=body.expires_at,
        url_status_code=body.url_status_code,
    )
    if job.status == "active" and job.quality_score >= 0.8:
        notifications.emit_notification(
            db,
            event_type="new_high_match",
            title=f"High-Quality Job: {job.title}",
            message=f"{job.company} ({job.location}) passed fraud screening with quality score {job.quality_score}.",
            metadata={"job_id": job.id},
        )
    return {
        "id": job.id,
        "title": job.title,
        "company": job.company,
        "status": job.status,
        "quality_score": job.quality_score,
        "fraud_confidence": job.fraud_confidence,
        "fraud_flags": job.fraud_flags,
        "fraud_evidence": job.fraud_evidence,
    }


@router.get("/jobs")
def api_list_jobs(db: Session = Depends(get_db)):
    jobs = db.query(JobPosting).order_by(JobPosting.created_at.desc()).limit(100).all()
    return [
        {
            "id": j.id,
            "title": j.title,
            "company": j.company,
            "application_url": j.application_url,
            "status": j.status,
            "quality_score": j.quality_score,
            "fraud_confidence": j.fraud_confidence,
            "fraud_flags": j.fraud_flags,
            "fraud_evidence": j.fraud_evidence,
        }
        for j in jobs
    ]


class LiveDiscoverInput(BaseModel):
    query: str = "Python Backend"
    location: str = "India"
    limit: int = 60
    max_age: str = "all"
    category: str = ""
    custom_sites: list[str] | None = None


class AutoPrepareInput(BaseModel):
    job_items: list[dict[str, Any]] | None = None


class ProfileUpdateInput(BaseModel):
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    work_authorization: str | None = None
    requires_sponsorship: bool | None = None
    min_salary_usd: float | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    portfolio_url: str | None = None
    notice_period: str | None = None
    skills: list[str] | None = None


@router.get("/profile")
def api_get_profile(db: Session = Depends(get_db)):
    p = db.query(CandidateProfile).filter(CandidateProfile.id == "default-candidate").first()
    if not p:
        p = CandidateProfile(id="default-candidate")
        db.add(p)
        db.commit()
        db.refresh(p)
    facts = p.verified_facts_json or {}
    return {
        "full_name": p.full_name,
        "email": p.email,
        "phone": p.phone,
        "location": p.location,
        "work_authorization": p.work_authorization,
        "requires_sponsorship": p.requires_sponsorship,
        "min_salary_usd": p.min_salary_usd,
        "linkedin_url": facts.get("linkedin_url", ""),
        "github_url": facts.get("github_url", ""),
        "portfolio_url": facts.get("portfolio_url", ""),
        "notice_period": facts.get("notice_period", "Immediate / 30 days"),
        "skills": facts.get("skills", []),
    }


@router.put("/profile")
def api_update_profile(body: ProfileUpdateInput, db: Session = Depends(get_db)):
    p = db.query(CandidateProfile).filter(CandidateProfile.id == "default-candidate").first()
    if not p:
        p = CandidateProfile(id="default-candidate")
        db.add(p)
    if body.full_name is not None:
        p.full_name = body.full_name
    if body.email is not None:
        p.email = body.email
    if body.phone is not None:
        p.phone = body.phone
    if body.location is not None:
        p.location = body.location
    if body.work_authorization is not None:
        p.work_authorization = body.work_authorization
    if body.requires_sponsorship is not None:
        p.requires_sponsorship = body.requires_sponsorship
    if body.min_salary_usd is not None:
        p.min_salary_usd = body.min_salary_usd
    facts = dict(p.verified_facts_json or {})
    if body.linkedin_url is not None:
        facts["linkedin_url"] = body.linkedin_url
    if body.github_url is not None:
        facts["github_url"] = body.github_url
    if body.portfolio_url is not None:
        facts["portfolio_url"] = body.portfolio_url
    if body.notice_period is not None:
        facts["notice_period"] = body.notice_period
    if body.skills is not None:
        facts["skills"] = body.skills
    p.verified_facts_json = facts
    db.commit()
    db.refresh(p)
    security_defence.record_audit_log(db, "user", "profile:update", "candidate_profile", p.id)
    return api_get_profile(db)


@router.post("/jobs/discover-live")
def api_discover_live_jobs(body: LiveDiscoverInput, db: Session = Depends(get_db)):
    return live_job_discovery.discover_live_jobs_from_internet(
        db,
        query=body.query,
        location=body.location,
        limit=body.limit,
        max_age=body.max_age,
        category=body.category,
        custom_sites=body.custom_sites,
    )


class InspectDestinationInput(BaseModel):
    application_url: str
    employer_name: str = ""


class VaultCreateInput(BaseModel):
    employer_domain: str
    account_email: str
    permission_state: str = "EMPLOYER_PORTAL_AUTOMATION_ALLOWED"


class FormMapInput(BaseModel):
    field_labels: list[str]


class MetricsInput(BaseModel):
    jobs: list[dict[str, Any]] = Field(default_factory=list)


@router.post("/autonomous/inspect-destination")
def api_inspect_destination(body: InspectDestinationInput):
    return autonomous_engine.inspect_job_destination(body.application_url, body.employer_name)


@router.get("/autonomous/vault")
def api_list_vault():
    return autonomous_engine.list_vault_accounts()


@router.post("/autonomous/vault")
def api_create_vault_account(body: VaultCreateInput, db: Session = Depends(get_db)):
    try:
        res = autonomous_engine.create_or_get_employer_credential(
            body.employer_domain, body.account_email, body.permission_state
        )
        security_defence.record_audit_log(
            db, "user", "vault:credential", "employer_vault", res["domain"], {"created": res["created"]}
        )
        return res
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/autonomous/vault/{domain}")
def api_delete_vault_account(domain: str, db: Session = Depends(get_db)):
    removed = autonomous_engine.delete_vault_account(domain)
    security_defence.record_audit_log(db, "user", "vault:delete", "employer_vault", domain, {"removed": removed})
    return {"domain": domain, "deleted": removed}


@router.post("/autonomous/form-map")
def api_form_map(body: FormMapInput, db: Session = Depends(get_db)):
    prof = api_get_profile(db)
    return autonomous_engine.map_form_fields_to_verified_facts(body.field_labels, prof)


@router.post("/autonomous/metrics")
def api_autonomous_metrics(body: MetricsInput, db: Session = Depends(get_db)):
    apps = [{"status": a.status} for a in db.query(ApplicationRecord).all()]
    return autonomous_engine.compute_latest_job_metrics(body.jobs, apps)


@router.post("/applications/auto-prepare")
def api_auto_prepare_eligible(body: AutoPrepareInput | None = None, db: Session = Depends(get_db)):
    items = body.job_items if body else None
    return live_job_discovery.auto_prepare_eligible_applications(db, job_items=items)


@router.api_route("/cron/discover", methods=["GET", "POST"])
def api_cron_discover(db: Session = Depends(get_db)):
    """Cloud scheduler entrypoint: runs every 2 hours to discover latest jobs and queue eligible auto-apply packets."""
    from datetime import datetime, timezone

    state = control_plane.get_or_create_control_state(db)
    if state.emergency_kill_switch or state.global_status in ("paused", "stopped", "killed"):
        return {
            "status": "skipped",
            "reason": f"Automation is {state.global_status} (kill_switch={state.emergency_kill_switch})",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    # Rotate focus queries safely across backend, AI, Java, and Full-Stack
    hour_slot = datetime.now(timezone.utc).hour
    queries = ["Python Backend", "AI Engineer", "Java Spring Boot", "Full-Stack"]
    q = queries[(hour_slot // 2) % len(queries)]

    disc = live_job_discovery.discover_live_jobs_from_internet(
        db, query=q, location="India", limit=35, max_age="3d"
    )
    prep = live_job_discovery.auto_prepare_eligible_applications(db, job_items=disc.get("jobs", []))
    security_defence.record_audit_log(
        db,
        "cloud_scheduler",
        "cron:discover_2h",
        "job_discovery",
        q,
        {
            "discovered_count": len(disc.get("jobs", [])),
            "prepared_count": prep.get("prepared_count", 0),
            "newly_queued_count": prep.get("newly_queued_count", 0),
        },
    )
    return {
        "status": "ok",
        "query": q,
        "discovered_count": len(disc.get("jobs", [])),
        "prepared_count": prep.get("prepared_count", 0),
        "newly_queued_count": prep.get("newly_queued_count", 0),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


class ApplicationResultInput(BaseModel):
    job_id: str | None = None
    title: str = "Role"
    company: str = "Company"
    application_url: str = ""
    status: str  # submitted | needs_user_action | needs_reconciliation | failed
    filled_fields: list[str] = Field(default_factory=list)
    note: str = ""
    idempotency_key: str | None = None


@router.post("/applications/report-result")
def api_report_application_result(body: ApplicationResultInput, db: Session = Depends(get_db)):
    """Record execution outcome reported by the Playwright browser auto-apply worker."""
    allowed = {"submitted", "needs_user_action", "needs_reconciliation", "failed"}
    st = body.status.strip().lower()
    if st not in allowed:
        raise HTTPException(status_code=400, detail=f"Invalid status '{body.status}'. Must be one of {sorted(allowed)}")

    from datetime import datetime, timezone
    import uuid

    # Find or create job stub if worker reports a job from another stateless container
    job = db.query(JobPosting).filter(JobPosting.id == body.job_id).first() if body.job_id else None
    if not job:
        job = job_quality.analyze_and_store_job(
            db, title=body.title, company=body.company,
            application_url=body.application_url or "https://example.com",
            description=f"{body.title} at {body.company}",
        )

    doc = db.query(DocumentVersion).filter(DocumentVersion.deleted.is_(False)).first()
    if not doc:
        doc = document_qa.generate_and_validate_document(
            db, "default-candidate", "resume", "pdf", {"Summary": "Candidate resume snapshot."}, is_original=True
        )

    idem = body.idempotency_key or f"worker-{job.id[:12]}-{uuid.uuid4().hex[:8]}"
    existing = db.query(ApplicationRecord).filter(ApplicationRecord.idempotency_key == idem).first()
    if existing:
        existing.status = st
        existing.confirmation_evidence = {"filled_fields": body.filled_fields, "note": body.note, "updated_at": datetime.now(timezone.utc).isoformat()}
        db.commit()
        db.refresh(existing)
        return {"id": existing.id, "status": existing.status, "updated": True}

    rec = ApplicationRecord(
        job_id=job.id,
        candidate_id="default-candidate",
        resume_version_id=doc.id,
        idempotency_key=idem,
        status=st,
        pre_submission_snapshot={"title": body.title, "company": body.company, "application_url": body.application_url},
        validation_checks={"reported_by": "playwright_worker"},
        confirmation_evidence={"filled_fields": body.filled_fields, "note": body.note, "reported_at": datetime.now(timezone.utc).isoformat()},
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    security_defence.record_audit_log(db, "playwright_worker", f"application:{st}", "application", rec.id, {"note": body.note})
    notifications.emit_notification(
        db,
        event_type="application_submitted" if st == "submitted" else "application_failed",
        title=f"Worker Report: {body.title} ({st.upper()})",
        message=body.note or f"Application status updated to {st}.",
        severity="info" if st == "submitted" else "warning",
    )
    return {"id": rec.id, "job_id": job.id, "status": rec.status, "updated": False}


@router.post("/documents/screen")
async def api_screen_resume(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Upload and screen a PDF/DOCX/TXT resume, scan for prompt injection, and auto-extract profile fields."""
    filename = file.filename or "resume.pdf"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ("pdf", "docx", "txt"):
        raise HTTPException(status_code=400, detail="Unsupported file type. Upload PDF, DOCX, or TXT.")

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    from pathlib import Path
    import tempfile
    extracted_text = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=f".{ext}") as tmp:
            tmp.write(raw_bytes)
            tmp_path = tmp.name
        if ext == "pdf":
            from pypdf import PdfReader
            reader = PdfReader(tmp_path)
            extracted_text = "\n".join(p.extract_text() or "" for p in reader.pages)
        elif ext == "docx":
            from docx import Document as DocxDocument
            doc = DocxDocument(tmp_path)
            extracted_text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        else:
            extracted_text = raw_bytes.decode("utf-8", errors="ignore")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not parse {ext.upper()} resume: {exc}")
    finally:
        if "tmp_path" in locals() and Path(tmp_path).exists():
            Path(tmp_path).unlink()

    scan = security_defence.scan_and_wrap_untrusted_data(extracted_text, source_type="uploaded_resume")
    extracted_profile = resume_autofill.extract_profile_from_resume_text(scan.sanitized_text)
    profile_saved = False
    updated_profile = None
    if not scan.injection_detected:
        updated_profile = resume_autofill.apply_extracted_fields_to_profile(db, extracted_profile)
        profile_saved = True

    saved_doc = None
    try:
        summary_lines = [
            f"{extracted_profile.get('full_name') or filename}",
            " | ".join(p for p in (extracted_profile.get("email"), extracted_profile.get("phone"), extracted_profile.get("linkedin_url")) if p),
            ", ".join(extracted_profile.get("skills") or []),
            scan.sanitized_text[:1800],
        ]
        saved_doc = document_qa.generate_and_validate_document(
            db,
            candidate_id="default-candidate",
            doc_type="resume",
            fmt="pdf" if ext == "pdf" else "docx",
            sections={"Uploaded Resume": "\n".join(ln for ln in summary_lines if ln.strip())},
            is_original=True,
        )
    except Exception:
        # Never fail screening if doc snapshot generation hits a formatting edge case
        saved_doc = None

    return {
        "ok": True,
        "filename": filename,
        "format": ext,
        "word_count": len(scan.sanitized_text.split()),
        "injection_detected": scan.injection_detected,
        "extracted_skills": extracted_profile["skills"],
        "extracted_profile": extracted_profile,
        "profile_saved": profile_saved,
        "updated_profile": updated_profile,
        "saved_document_id": saved_doc.id if saved_doc else None,
        "saved_version_num": saved_doc.version_num if saved_doc else None,
        "qa_passed": len(scan.sanitized_text.strip()) > 30 and not scan.injection_detected,
        "preview": scan.sanitized_text[:800],
    }


# --- F: Application Validation ---
@router.post("/applications/submit")
def api_submit_application(body: ApplicationSubmitInput, db: Session = Depends(get_db)):
    try:
        app_rec = application_validator.submit_application(
            db,
            agent_name=body.agent_name,
            job_id=body.job_id,
            candidate_id=body.candidate_id,
            resume_version_id=body.resume_version_id,
            form_answers=body.form_answers,
            expected_employer=body.expected_employer,
            expected_position=body.expected_position,
            expected_url=body.expected_url,
            idempotency_key=body.idempotency_key,
            approval_id=body.approval_id,
            simulated_outcome=body.simulated_outcome,
        )
        return {
            "id": app_rec.id,
            "status": app_rec.status,
            "validation_checks": app_rec.validation_checks,
            "pre_submission_snapshot": app_rec.pre_submission_snapshot,
            "confirmation_evidence": app_rec.confirmation_evidence,
        }
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/applications")
def api_list_applications(db: Session = Depends(get_db)):
    apps = db.query(ApplicationRecord).order_by(ApplicationRecord.created_at.desc()).limit(100).all()
    return [
        {
            "id": a.id,
            "job_id": a.job_id,
            "resume_version_id": a.resume_version_id,
            "status": a.status,
            "confirmation_evidence": a.confirmation_evidence,
            "created_at": a.created_at.isoformat(),
        }
        for a in apps
    ]


# --- G: Email Intelligence ---
@router.get("/email/status")
def api_email_status(db: Session = Depends(get_db)):
    integ = email_intelligence.get_or_create_email_integration(db)
    threads = db.query(EmailThread).order_by(EmailThread.updated_at.desc()).limit(50).all()
    return {
        "oauth_connected": integ.oauth_connected,
        "account_email": integ.account_email,
        "sent_today": integ.sent_today,
        "sent_this_hour": integ.sent_this_hour,
        "threads": [
            {
                "id": t.id,
                "external_thread_id": t.external_thread_id,
                "recipient_email": t.recipient_email,
                "subject": t.subject,
                "classification": t.classification,
                "bounced": t.bounced,
                "opt_out_requested": t.opt_out_requested,
                "follow_up_cancelled": t.follow_up_cancelled,
                "delivery_status": t.delivery_status,
            }
            for t in threads
        ],
    }


@router.post("/email/oauth/connect")
def api_connect_gmail(body: GmailConnectInput, db: Session = Depends(get_db)):
    integ = email_intelligence.connect_gmail_oauth(db, body.account_email, body.token_ref)
    return {"oauth_connected": integ.oauth_connected, "account_email": integ.account_email}


@router.post("/email/oauth/revoke")
def api_revoke_gmail(db: Session = Depends(get_db)):
    integ = email_intelligence.revoke_gmail_oauth(db)
    return {"oauth_connected": integ.oauth_connected}


@router.post("/email/send")
def api_send_email(body: EmailSendInput, db: Session = Depends(get_db)):
    try:
        t = email_intelligence.send_tracked_email(db, body.recipient_email, body.subject, body.body, body.thread_id)
        return {"thread_id": t.external_thread_id, "delivery_status": t.delivery_status}
    except (PermissionError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/email/sync-reply")
def api_sync_reply(body: EmailReplyInput, db: Session = Depends(get_db)):
    try:
        t = email_intelligence.sync_reply_to_thread(db, body.external_thread_id, body.reply_body, body.subject)
        return {
            "external_thread_id": t.external_thread_id,
            "classification": t.classification,
            "bounced": t.bounced,
            "opt_out_requested": t.opt_out_requested,
            "follow_up_cancelled": t.follow_up_cancelled,
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- H: Document Quality Assurance ---
@router.post("/documents/generate")
def api_generate_document(body: DocumentGenerateInput, db: Session = Depends(get_db)):
    try:
        doc = document_qa.generate_and_validate_document(
            db, body.candidate_id, body.doc_type, body.format, body.sections, body.is_original
        )
        return {
            "id": doc.id,
            "doc_type": doc.doc_type,
            "version_num": doc.version_num,
            "format": doc.format,
            "is_original": doc.is_original,
            "facts_hash": doc.facts_hash,
            "qa_passed": doc.qa_passed,
            "qa_report": doc.qa_report,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/documents")
def api_list_documents(db: Session = Depends(get_db)):
    docs = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.deleted.is_(False))
        .order_by(DocumentVersion.created_at.desc())
        .all()
    )
    return [
        {
            "id": d.id,
            "doc_type": d.doc_type,
            "version_num": d.version_num,
            "format": d.format,
            "is_original": d.is_original,
            "qa_passed": d.qa_passed,
            "qa_report": d.qa_report,
        }
        for d in docs
    ]


# --- I: Durable Workflows ---
@router.get("/workflows")
def api_list_workflows(db: Session = Depends(get_db)):
    wfs = db.query(WorkflowRun).order_by(WorkflowRun.created_at.desc()).limit(100).all()
    return [
        {
            "id": w.id,
            "workflow_type": w.workflow_type,
            "agent_name": w.agent_name,
            "status": w.status,
            "current_step": w.current_step,
            "retry_count": w.retry_count,
            "error_message": w.error_message,
        }
        for w in wfs
    ]


@router.post("/workflows/{workflow_id}/cancel")
def api_cancel_workflow(workflow_id: str, db: Session = Depends(get_db)):
    try:
        wf = durable_workflow.cancel_workflow(db, workflow_id)
        return {"id": wf.id, "status": wf.status}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/workflows/{workflow_id}/recover")
def api_recover_workflow(workflow_id: str, note: str = "Manual recovery", mark_completed: bool = False, db: Session = Depends(get_db)):
    try:
        wf = durable_workflow.manual_recover_workflow(db, workflow_id, note, mark_completed)
        return {"id": wf.id, "status": wf.status}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- J: Privacy & Data Control ---
@router.get("/privacy/export")
def api_export_data(db: Session = Depends(get_db)):
    return privacy_control.export_personal_data(db)


@router.put("/privacy/retention")
def api_update_retention(body: RetentionUpdate, db: Session = Depends(get_db)):
    p = privacy_control.update_retention_policy(db, body.personal_data_days, body.audit_log_days, body.backup_retention_days)
    return {"personal_data_days": p.personal_data_days, "audit_log_days": p.audit_log_days, "backup_retention_days": p.backup_retention_days}


@router.post("/privacy/resumes/delete")
def api_delete_resumes(db: Session = Depends(get_db)):
    return privacy_control.delete_uploaded_resumes(db)


@router.post("/privacy/integrations/revoke")
def api_revoke_integrations(db: Session = Depends(get_db)):
    return privacy_control.revoke_all_external_integrations(db)


@router.post("/privacy/account/delete")
def api_delete_account(db: Session = Depends(get_db)):
    return privacy_control.delete_account_and_data(db)


@router.get("/privacy/activity")
def api_security_activity(db: Session = Depends(get_db)):
    return privacy_control.get_security_activity(db)


# --- K: Production Ops & Monitoring ---
@router.get("/ops/health")
def api_health():
    return monitoring.get_health_status()


@router.get("/ops/metrics")
def api_metrics(db: Session = Depends(get_db)):
    return monitoring.get_performance_metrics(db)


@router.post("/ops/backup-test")
def api_backup_test():
    return monitoring.run_backup_and_restore_check()


@router.get("/ops/incidents")
def api_list_incidents(db: Session = Depends(get_db)):
    incs = db.query(IncidentLog).order_by(IncidentLog.created_at.desc()).limit(50).all()
    return [
        {"id": i.id, "severity": i.severity, "component": i.component, "summary": i.summary, "status": i.status}
        for i in incs
    ]


@router.post("/ops/incidents")
def api_create_incident(body: IncidentCreate, db: Session = Depends(get_db)):
    inc = monitoring.create_incident(db, body.severity, body.component, body.summary)
    return {"id": inc.id, "status": inc.status}


# --- L: Notifications ---
@router.get("/notifications")
def api_list_notifications(unread_only: bool = False, db: Session = Depends(get_db)):
    items = notifications.list_notifications(db, unread_only=unread_only)
    return [
        {
            "id": n.id,
            "event_type": n.event_type,
            "severity": n.severity,
            "title": n.title,
            "message": n.message,
            "read": n.read,
            "created_at": n.created_at.isoformat(),
        }
        for n in items
    ]


@router.get("/notifications/preferences")
def api_get_notification_prefs(db: Session = Depends(get_db)):
    prefs = db.query(NotificationPreference).all()
    return [{"event_type": p.event_type, "enabled": p.enabled, "channel": p.channel} for p in prefs]


@router.put("/notifications/preferences/{event_type}")
def api_update_notification_pref(event_type: str, body: NotificationPrefUpdate, db: Session = Depends(get_db)):
    try:
        p = notifications.set_notification_preference(db, event_type, body.enabled, body.channel)
        return {"event_type": p.event_type, "enabled": p.enabled, "channel": p.channel}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
