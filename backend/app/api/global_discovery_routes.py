"""FastAPI routes for Global Job Discovery & Company Career Site Intelligence (/api/v2/discovery)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.global_discovery.ats_adapters import ATS_ADAPTERS, detect_ats_and_board
from app.global_discovery.company_discovery import CompanyDiscoveryWorker
from app.global_discovery.global_connectors import CONNECTOR_REGISTRY
from app.global_discovery.permission_registry import (
    enforce_collection_permission,
    get_source_permission,
    list_source_permissions,
)
from app.global_discovery.pipeline import (
    CandidateMatchProfile,
    DiscoveryWorkerRuntime,
    build_source_coverage_report,
    deduplicate_jobs,
    score_job_match_100,
    sort_latest_first,
)
from app.global_discovery.schema import NormalizedJob

discovery_router = APIRouter(prefix="/api/v2/discovery", tags=["Global Job Discovery"])

# Shared runtime instances (cloud workers can hydrate from DB via restore_state)
_company_worker = CompanyDiscoveryWorker()
_runtime = DiscoveryWorkerRuntime(max_retries=3)
_last_jobs_by_source: dict[str, list[NormalizedJob]] = {}


class ATSDetectInput(BaseModel):
    url: str


class ATSFetchInput(BaseModel):
    provider_id: str
    board_id: str
    company_name: str = ""


class RegisterCompanyInput(BaseModel):
    company_name: str
    website_or_career_url: str
    candidate_career_links: list[str] = Field(default_factory=list)


class Match100Input(BaseModel):
    job: NormalizedJob
    candidate: CandidateMatchProfile


class RunDiscoveryInput(BaseModel):
    query: str = "Python Backend"
    location: str = "India"
    sources: list[str] | None = None
    include_handoffs: bool = True


@discovery_router.get("/permissions")
def api_list_permissions(region: str | None = None):
    return [r.model_dump() for r in list_source_permissions(region)]


@discovery_router.get("/permissions/{source_id}")
def api_get_permission(source_id: str):
    return get_source_permission(source_id).model_dump()


@discovery_router.get("/connectors")
def api_list_connectors():
    return {
        "connectors": [c.status() for c in CONNECTOR_REGISTRY.values()],
        "ats_adapters": [
            {
                "provider_id": pid,
                "display_name": a.display_name,
                "permission_status": get_source_permission(pid).status.value,
                "public_api_supported": a.build_endpoint("example") is not None,
            }
            for pid, a in ATS_ADAPTERS.items()
        ],
    }


@discovery_router.get("/coverage-report")
def api_coverage_report():
    return build_source_coverage_report(_last_jobs_by_source, _runtime)


@discovery_router.post("/ats/detect")
def api_detect_ats(body: ATSDetectInput):
    return detect_ats_and_board(body.url)


@discovery_router.post("/ats/fetch")
def api_fetch_ats(body: ATSFetchInput):
    adapter = ATS_ADAPTERS.get(body.provider_id.strip().lower())
    if not adapter:
        raise HTTPException(status_code=404, detail=f"Unknown ATS provider '{body.provider_id}'")
    try:
        jobs = adapter.fetch_jobs(body.board_id, company_name=body.company_name)
        _last_jobs_by_source[body.provider_id] = jobs
        return {"provider_id": body.provider_id, "board_id": body.board_id, "count": len(jobs), "jobs": [j.model_dump() for j in jobs]}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@discovery_router.post("/companies/register")
def api_register_company(body: RegisterCompanyInput):
    try:
        rec = _company_worker.register_company(
            body.company_name, body.website_or_career_url, body.candidate_career_links
        )
        return rec.model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@discovery_router.get("/companies")
def api_list_companies():
    return _company_worker.list_companies()


@discovery_router.post("/companies/recheck-permissions")
def api_recheck_company_permissions():
    return _company_worker.recheck_permissions()


@discovery_router.post("/match-100")
def api_match_100(body: Match100Input):
    return score_job_match_100(body.job, body.candidate)


@discovery_router.get("/worker/status")
def api_worker_status():
    return {
        **_runtime.snapshot_state(),
        "dead_letters": _runtime.dead_letters[-20:],
    }


@discovery_router.post("/worker/pause")
def api_worker_pause():
    _runtime.pause()
    return {"paused": True}


@discovery_router.post("/worker/resume")
def api_worker_resume():
    _runtime.resume()
    return {"paused": False}


@discovery_router.post("/run")
def api_run_discovery(body: RunDiscoveryInput):
    if _runtime.paused:
        return {"status": "paused", "jobs": [], "handoffs": []}

    target_sources = body.sources or list(CONNECTOR_REGISTRY.keys())
    fetched_by_source: dict[str, list[NormalizedJob]] = {}
    handoffs: list[dict[str, Any]] = []
    skipped: dict[str, str] = {}

    for sid in target_sources:
        conn = CONNECTOR_REGISTRY.get(sid)
        if not conn:
            skipped[sid] = "unknown_source"
            continue
        st = conn.status()
        if st["connector_state"] == "working":
            idem = f"{sid}|{body.query.lower()}|{body.location.lower()}|{_runtime.last_sync_at or 'init'}"
            res = _runtime.execute_with_retry(
                sid,
                idem,
                lambda c=conn: c.fetch(body.query, body.location, page=1),
                base_backoff=0.1,
            )
            if res["status"] == "ok":
                fetched_by_source[sid] = res["jobs"]
                _last_jobs_by_source[sid] = res["jobs"]
            else:
                skipped[sid] = res["status"]
        else:
            gate = enforce_collection_permission(sid)
            skipped[sid] = st["connector_state"]
            if body.include_handoffs:
                url = conn.build_handoff_url(body.query, body.location)
                if url:
                    handoffs.append({
                        "source_id": sid,
                        "display_name": st["display_name"],
                        "region": st["region"],
                        "permission_status": gate["status"],
                        "url": url,
                    })

    all_jobs = [j for lst in fetched_by_source.values() for j in lst]
    unique = sort_latest_first(deduplicate_jobs(all_jobs))
    report = build_source_coverage_report(fetched_by_source, _runtime)
    return {
        "status": "ok",
        "total_fetched": len(all_jobs),
        "unique_count": len(unique),
        "jobs": [j.model_dump() for j in unique],
        "handoffs": handoffs,
        "skipped": skipped,
        "coverage_report": report,
    }
