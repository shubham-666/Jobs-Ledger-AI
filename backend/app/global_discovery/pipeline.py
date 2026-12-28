"""Sections 5, 6, 7, 8 & 9 — Job Pipeline, 100-Point Matching, Worker Runtime & Coverage Report."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.global_discovery.global_connectors import CONNECTOR_REGISTRY
from app.global_discovery.schema import NormalizedJob, compute_freshness_bucket


# ---------------------------------------------------------------------------
# Section 5 & 6: Deduplication (Prefer Canonical Employer Page) & Latest Sort
# ---------------------------------------------------------------------------
def deduplicate_jobs(jobs: list[NormalizedJob]) -> list[NormalizedJob]:
    """Deduplicate across aggregators and employer career pages; prefer canonical employer URL."""
    by_key: dict[str, NormalizedJob] = {}
    for job in jobs:
        key = job.dedup_key or f"{job.company.lower()}|{job.title.lower()}"
        existing = by_key.get(key)
        if not existing:
            by_key[key] = job
            continue
        # Prefer direct employer career site over aggregator
        if job.is_direct_employer and not existing.is_direct_employer:
            by_key[key] = job
            continue
        # Prefer record with real published_at over missing date
        if job.published_at and not existing.published_at:
            by_key[key] = job
            continue
        # Prefer higher authenticity score
        if job.authenticity_score > existing.authenticity_score:
            by_key[key] = job
    return list(by_key.values())


def sort_latest_first(jobs: list[NormalizedJob]) -> list[NormalizedJob]:
    """Strictly prioritize 24h -> 3d -> 7d -> older -> unknown (never fake dates)."""
    rank_map = {"24h": 0, "3d": 1, "7d": 2, "older": 3, "unknown": 99}
    return sorted(
        jobs,
        key=lambda j: (
            0 if j.status == "active" else 1,
            rank_map.get(j.freshness_bucket, 99),
            0 if j.is_direct_employer else 1,
            -j.authenticity_score,
        ),
    )


# ---------------------------------------------------------------------------
# Section 7: Candidate Matching — Exact 100-Point Rubric
# ---------------------------------------------------------------------------
class CandidateMatchProfile(BaseModel):
    skills: list[str] = Field(default_factory=list)
    years_experience: float = 0.0
    qualifications: list[str] = Field(default_factory=list)
    preferred_countries: list[str] = Field(default_factory=lambda: ["IN"])
    open_to_remote: bool = True
    work_authorized_countries: list[str] = Field(default_factory=lambda: ["IN"])
    requires_sponsorship_outside_authorized: bool = True
    excluded_employers: list[str] = Field(default_factory=list)
    resume_keywords: list[str] = Field(default_factory=list)
    meets_application_requirements: bool = True


def score_job_match_100(job: NormalizedJob, candidate: CandidateMatchProfile) -> dict[str, Any]:
    """Exact Section 7 weighted compatibility scoring (max 100 pts) with hard eligibility overrides."""
    mandatory_failures: list[str] = []

    if job.status in ("expired", "scam"):
        mandatory_failures.append(f"Job status is '{job.status}'")
    if "invalid_application_url" in job.authenticity_flags:
        mandatory_failures.append("Invalid application URL")
    if any(ex.lower() == job.company.lower() for ex in candidate.excluded_employers):
        mandatory_failures.append(f"Employer '{job.company}' is excluded by candidate policy")

    # 1. Skills: 25 pts
    cand_skills = {s.lower() for s in candidate.skills}
    req_skills = {s.lower() for s in job.skills}
    if req_skills:
        matched_sk = sorted(cand_skills & req_skills)
        missing_sk = sorted(req_skills - cand_skills)
        skills_pts = round(25.0 * (len(matched_sk) / len(req_skills)), 2)
    else:
        matched_sk, missing_sk = [], []
        skills_pts = 15.0  # neutral when listing omits structured skills

    # 2. Experience: 20 pts
    if job.experience_min_years is None:
        exp_pts = 15.0
    elif candidate.years_experience >= job.experience_min_years:
        exp_pts = 20.0
    else:
        gap = job.experience_min_years - candidate.years_experience
        exp_pts = max(0.0, round(20.0 - gap * 5.0, 2))
        if gap > 3:
            mandatory_failures.append(f"Experience gap of {gap:.1f} years exceeds hard limit")

    # 3. Qualifications: 15 pts
    cand_quals = {q.lower() for q in candidate.qualifications}
    req_quals = {q.lower() for q in job.qualifications}
    if req_quals:
        overlap = len(cand_quals & req_quals)
        qual_pts = round(15.0 * (overlap / len(req_quals)), 2)
    else:
        qual_pts = 12.0

    # 4. Location & remote eligibility: 10 pts
    pref_c = {c.upper() for c in candidate.preferred_countries}
    if job.remote_mode == "remote" and candidate.open_to_remote:
        loc_pts = 10.0
    elif job.country.upper() in pref_c:
        loc_pts = 10.0
    elif job.country in ("Unknown", "Global / Remote"):
        loc_pts = 6.0
    else:
        loc_pts = 2.0

    # 5. Work authorization & sponsorship: 10 pts
    auth_c = {c.upper() for c in candidate.work_authorized_countries}
    if job.country.upper() in auth_c:
        auth_pts = 10.0
    elif job.sponsorship_status == "not_sponsored" and candidate.requires_sponsorship_outside_authorized:
        auth_pts = 0.0
        mandatory_failures.append(f"No sponsorship offered for {job.country} where authorization is not verified")
    elif job.sponsorship_status == "sponsored":
        auth_pts = 10.0
    else:
        auth_pts = 5.0

    # 6. Freshness: 10 pts
    fresh_pts_map = {"24h": 10.0, "3d": 8.0, "7d": 6.0, "older": 3.0, "unknown": 4.0}
    fresh_pts = fresh_pts_map.get(job.freshness_bucket, 4.0)

    # 7. Resume relevance: 5 pts
    rkw = {k.lower() for k in candidate.resume_keywords}
    if rkw:
        desc_low = f"{job.title} {job.description}".lower()
        hits = sum(1 for k in rkw if k in desc_low)
        resume_pts = round(5.0 * (hits / len(rkw)), 2)
    else:
        resume_pts = 3.0

    # 8. Application requirements fit: 5 pts
    req_fit_pts = 5.0 if candidate.meets_application_requirements else 0.0
    if not candidate.meets_application_requirements:
        mandatory_failures.append("Candidate does not meet mandatory application requirements")

    total = round(skills_pts + exp_pts + qual_pts + loc_pts + auth_pts + fresh_pts + resume_pts + req_fit_pts, 2)
    eligible = len(mandatory_failures) == 0

    if not eligible:
        recommendation = "ineligible"
    elif total >= 80.0:
        recommendation = "apply"
    elif total >= 65.0:
        recommendation = "review"
    else:
        recommendation = "skip"

    return {
        "job_id": job.id,
        "total_score": total,
        "max_score": 100.0,
        "eligible": eligible,
        "recommendation": recommendation,
        "mandatory_failures": mandatory_failures,
        "breakdown": {
            "skills": skills_pts,
            "experience": exp_pts,
            "qualifications": qual_pts,
            "location_remote": loc_pts,
            "work_authorization_sponsorship": auth_pts,
            "freshness": fresh_pts,
            "resume_relevance": resume_pts,
            "application_requirements_fit": req_fit_pts,
        },
        "matched_skills": matched_sk,
        "missing_skills": missing_sk,
    }


# ---------------------------------------------------------------------------
# Section 8: Cloud Discovery Worker Runtime (Locking, Backoff, DLQ, Recovery)
# ---------------------------------------------------------------------------
class DiscoveryWorkerRuntime:
    def __init__(self, max_retries: int = 3):
        self.paused: bool = False
        self.max_retries = max_retries
        self.locks: dict[str, float] = {}
        self.cursors: dict[str, str] = {}
        self.last_request_ts: dict[str, float] = {}
        self.processed_keys: set[str] = set()
        self.dead_letters: list[dict[str, Any]] = []
        self.source_health: dict[str, dict[str, Any]] = {}
        self.request_count: int = 0
        self.last_sync_at: str | None = None

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def acquire_lock(self, key: str, ttl_seconds: float = 60.0) -> bool:
        now = time.time()
        exp = self.locks.get(key, 0.0)
        if exp > now:
            return False
        self.locks[key] = now + ttl_seconds
        return True

    def release_lock(self, key: str) -> None:
        self.locks.pop(key, None)

    def check_rate_limit(self, source_id: str, rate_limit_per_min: int) -> bool:
        min_interval = 60.0 / max(1, rate_limit_per_min)
        now = time.time()
        last = self.last_request_ts.get(source_id, 0.0)
        if (now - last) < min_interval:
            return False
        self.last_request_ts[source_id] = now
        return True

    def execute_with_retry(
        self,
        source_id: str,
        idempotency_key: str,
        fn: Callable[[], list[NormalizedJob]],
        base_backoff: float = 0.01,
    ) -> dict[str, Any]:
        """Execute a fetch with idempotency, lock, exponential backoff, retry limit, and DLQ."""
        if self.paused:
            return {"status": "paused", "jobs": [], "retries": 0}
        if idempotency_key in self.processed_keys:
            return {"status": "skipped_duplicate", "jobs": [], "retries": 0}
        if not self.acquire_lock(source_id):
            return {"status": "locked", "jobs": [], "retries": 0}

        try:
            last_err = ""
            for attempt in range(self.max_retries + 1):
                try:
                    self.request_count += 1
                    jobs = fn()
                    self.processed_keys.add(idempotency_key)
                    now_iso = datetime.now(timezone.utc).isoformat()
                    self.last_sync_at = now_iso
                    self.source_health[source_id] = {
                        "state": "healthy",
                        "last_success_at": now_iso,
                        "jobs_fetched": len(jobs),
                        "last_error": None,
                    }
                    return {"status": "ok", "jobs": jobs, "retries": attempt}
                except Exception as exc:
                    last_err = str(exc)
                    if attempt < self.max_retries:
                        # Exponential backoff (kept tiny when base_backoff is small for tests)
                        delay = base_backoff * (2 ** attempt)
                        if delay > 0:
                            time.sleep(min(delay, 2.0))
            dlq_item = {
                "source_id": source_id,
                "idempotency_key": idempotency_key,
                "error": last_err,
                "retries": self.max_retries,
                "failed_at": datetime.now(timezone.utc).isoformat(),
            }
            self.dead_letters.append(dlq_item)
            self.source_health[source_id] = {
                "state": "failed",
                "last_success_at": self.source_health.get(source_id, {}).get("last_success_at"),
                "jobs_fetched": 0,
                "last_error": last_err,
            }
            return {"status": "dead_lettered", "jobs": [], "retries": self.max_retries, "error": last_err}
        finally:
            self.release_lock(source_id)

    def snapshot_state(self) -> dict[str, Any]:
        return {
            "paused": self.paused,
            "cursors": dict(self.cursors),
            "processed_count": len(self.processed_keys),
            "dead_letter_count": len(self.dead_letters),
            "request_count": self.request_count,
            "last_sync_at": self.last_sync_at,
            "source_health": dict(self.source_health),
        }

    def restore_state(self, snapshot: dict[str, Any]) -> None:
        self.paused = bool(snapshot.get("paused", False))
        self.cursors = dict(snapshot.get("cursors", {}))
        self.request_count = int(snapshot.get("request_count", 0))
        self.last_sync_at = snapshot.get("last_sync_at")
        self.source_health = dict(snapshot.get("source_health", {}))


# ---------------------------------------------------------------------------
# Section 9: Source Coverage Report
# ---------------------------------------------------------------------------
def build_source_coverage_report(
    jobs_by_source: dict[str, list[NormalizedJob]],
    runtime: DiscoveryWorkerRuntime,
) -> dict[str, Any]:
    working_sources: list[str] = []
    permission_pending_sources: list[str] = []
    failed_sources: list[str] = []

    for sid, conn in CONNECTOR_REGISTRY.items():
        st = conn.status()["connector_state"]
        health = runtime.source_health.get(sid, {}).get("state")
        if health == "failed":
            failed_sources.append(sid)
        elif st == "working":
            working_sources.append(sid)
        else:
            permission_pending_sources.append(sid)

    all_jobs = [j for lst in jobs_by_source.values() for j in lst]
    unique_jobs = deduplicate_jobs(all_jobs)

    freshness = {"24h": 0, "3d": 0, "7d": 0, "older": 0, "unknown": 0}
    for j in unique_jobs:
        b, _ = compute_freshness_bucket(j.published_at)
        freshness[b] = freshness.get(b, 0) + 1

    return {
        "integrated_sources_count": len(CONNECTOR_REGISTRY),
        "working_sources": working_sources,
        "permission_pending_sources": permission_pending_sources,
        "failed_sources": failed_sources,
        "jobs_fetched_per_source": {k: len(v) for k, v in jobs_by_source.items()},
        "total_jobs_fetched": len(all_jobs),
        "unique_jobs_after_deduplication": len(unique_jobs),
        "freshness_distribution": freshness,
        "last_successful_synchronization": runtime.last_sync_at,
    }
