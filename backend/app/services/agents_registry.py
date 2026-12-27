from __future__ import annotations

from typing import Any
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models.v2_entities import AgentRunLog

SPECIALIZED_AGENTS = [
    {"id": "1", "name": "job_discovery_agent", "responsibility": "Discover jobs from authorized sources", "allowed_tools": ["fetch_job_board"]},
    {"id": "2", "name": "job_normalization_agent", "responsibility": "Normalize raw job schemas", "allowed_tools": ["normalize_job"]},
    {"id": "3", "name": "job_matching_agent", "responsibility": "Compute weighted 80%+ match scores", "allowed_tools": ["score_job"]},
    {"id": "4", "name": "eligibility_agent", "responsibility": "Enforce hard eligibility and sponsorship rules", "allowed_tools": ["check_eligibility"]},
    {"id": "5", "name": "country_risk_agent", "responsibility": "Evaluate authoritative country risk snapshots", "allowed_tools": ["check_country_risk"]},
    {"id": "6", "name": "resume_agent", "responsibility": "Generate and QA-validate PDF/DOCX resumes", "allowed_tools": ["generate_document", "validate_document"]},
    {"id": "7", "name": "application_preparation_agent", "responsibility": "Map fields and prepare pre-submission snapshot", "allowed_tools": ["fill_application_form"]},
    {"id": "8", "name": "application_execution_agent", "responsibility": "Submit approved applications and verify confirmation", "allowed_tools": ["submit_application"]},
    {"id": "9", "name": "recruiter_discovery_agent", "responsibility": "Identify public recruiter/hiring manager contacts", "allowed_tools": ["discover_recruiters"]},
    {"id": "10", "name": "outreach_agent", "responsibility": "Draft role-specific personalized outreach", "allowed_tools": ["send_email"]},
    {"id": "11", "name": "email_response_agent", "responsibility": "Classify replies, bounces, and interview invites", "allowed_tools": ["sync_replies"]},
    {"id": "12", "name": "follow_up_agent", "responsibility": "Schedule and cancel follow-ups on reply/opt-out", "allowed_tools": ["schedule_followup"]},
    {"id": "13", "name": "interview_agent", "responsibility": "Track interview rounds, prep, offers, and negotiations", "allowed_tools": ["manage_interview"]},
    {"id": "14", "name": "career_memory_agent", "responsibility": "Record verified feedback and career preferences", "allowed_tools": ["store_memory"]},
    {"id": "15", "name": "quality_assurance_agent", "responsibility": "Audit documents, fraud signals, and submissions", "allowed_tools": ["run_qa"]},
    {"id": "16", "name": "security_and_policy_agent", "responsibility": "Enforce prompt-injection defence and policy compliance", "allowed_tools": ["scan_untrusted"]},
    {"id": "17", "name": "central_orchestrator", "responsibility": "Coordinate deterministic workflow handoffs", "allowed_tools": ["dispatch_workflow"]},
]


class AgentExecutionInput(BaseModel):
    agent_name: str
    tool_name: str
    payload: dict[str, Any]


class AgentExecutionOutput(BaseModel):
    agent_name: str
    accepted: bool
    result: dict[str, Any]


def execute_typed_agent_step(db: Session, req: AgentExecutionInput) -> AgentExecutionOutput:
    """Validate agent identity, least-privilege tool allowlist, and log structured I/O."""
    spec = next((a for a in SPECIALIZED_AGENTS if a["name"] == req.agent_name), None)
    if not spec:
        raise ValueError(f"Unknown specialized agent: {req.agent_name}")
    if req.tool_name not in spec["allowed_tools"]:
        log = AgentRunLog(
            agent_name=req.agent_name,
            input_json=req.payload,
            output_json={"error": f"Tool '{req.tool_name}' denied by least-privilege policy"},
            status="blocked",
        )
        db.add(log)
        db.commit()
        raise PermissionError(f"Agent '{req.agent_name}' cannot invoke '{req.tool_name}'")

    output_data = {"tool": req.tool_name, "responsibility": spec["responsibility"], "validated": True}
    log = AgentRunLog(agent_name=req.agent_name, input_json=req.payload, output_json=output_data, status="success")
    db.add(log)
    db.commit()
    return AgentExecutionOutput(agent_name=req.agent_name, accepted=True, result=output_data)
