"""Section 3 — Autonomous Company Discovery Worker.

Discovers companies from any authorized public input/directory (never restricted to a
hardcoded list), verifies company domains, detects official career pages & ATS providers,
registers verified sources, and tracks newly opened, modified, and closed vacancies.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

from pydantic import BaseModel, Field

from app.global_discovery.ats_adapters import ATS_ADAPTERS, detect_ats_and_board
from app.global_discovery.permission_registry import enforce_collection_permission
from app.global_discovery.schema import NormalizedJob, extract_domain, is_valid_http_url


class DiscoveredCompanyRecord(BaseModel):
    domain: str
    company_name: str
    career_page_url: str | None = None
    ats_provider: str | None = None
    board_id: str | None = None
    collection_allowed: bool = False
    permission_status: str = "PERMISSION_UNKNOWN"
    health_status: str = "healthy"
    last_verified_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    known_job_hashes: dict[str, str] = Field(default_factory=dict)  # source_job_id -> content_hash
    last_diff: dict[str, list[str]] = Field(default_factory=dict)


def _job_content_hash(job: NormalizedJob) -> str:
    raw = f"{job.title}|{job.location}|{job.description[:400]}|{job.salary_min}|{job.salary_max}|{job.status}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class CompanyDiscoveryWorker:
    """Stateless-friendly registry and lifecycle manager for verified company career sources."""

    def __init__(self):
        self.companies: dict[str, DiscoveredCompanyRecord] = {}

    def extract_career_links_from_html(self, base_url: str, html: str) -> list[str]:
        """Extract candidate career/ATS links from public homepage HTML."""
        links: list[str] = []
        for href in re.findall(r'href=["\']([^"\']+)["\']', html or "", flags=re.I):
            full = urljoin(base_url, href.strip())
            if not is_valid_http_url(full):
                continue
            low = full.lower()
            if any(k in low for k in ("/careers", "/jobs", "greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com", "recruitee.com", "personio.", "teamtailor.com", "breezy.hr", "rippling.com", "myworkdayjobs.com", "icims.com", "successfactors.", "taleo.net", "csod.com")):
                if full not in links:
                    links.append(full)
        return links

    def register_company(
        self,
        company_name: str,
        website_or_career_url: str,
        candidate_career_links: list[str] | None = None,
    ) -> DiscoveredCompanyRecord:
        """Verify domain, identify career page, detect ATS/board ID, and register source."""
        if not is_valid_http_url(website_or_career_url):
            raise ValueError(f"Invalid company URL: {website_or_career_url}")
        domain = extract_domain(website_or_career_url)
        if not domain:
            raise ValueError(f"Could not extract domain from URL: {website_or_career_url}")

        urls_to_check = [website_or_career_url] + list(candidate_career_links or [])
        career_url = website_or_career_url
        ats_info: dict[str, Any] = {"detected": False}
        for u in urls_to_check:
            info = detect_ats_and_board(u)
            if info["detected"]:
                ats_info = info
                career_url = u
                break
            if any(k in u.lower() for k in ("/careers", "/jobs")):
                career_url = u

        rec = DiscoveredCompanyRecord(
            domain=domain,
            company_name=company_name.strip() or domain,
            career_page_url=career_url,
            ats_provider=ats_info.get("ats_provider"),
            board_id=ats_info.get("board_id"),
            collection_allowed=bool(ats_info.get("collection_allowed")),
            permission_status=ats_info.get("permission_status", "PERMISSION_UNKNOWN"),
            health_status="healthy",
        )
        # Preserve known hashes on re-registration
        if domain in self.companies:
            rec.known_job_hashes = self.companies[domain].known_job_hashes
        self.companies[domain] = rec
        return rec

    def diff_vacancies(self, domain: str, latest_jobs: list[NormalizedJob]) -> dict[str, list[str]]:
        """Detect newly opened, modified, and closed positions since the previous snapshot."""
        dom = domain.lower().removeprefix("www.")
        rec = self.companies.get(dom)
        if not rec:
            raise KeyError(f"Company domain not registered: {dom}")

        prev = rec.known_job_hashes
        curr: dict[str, str] = {}
        new_ids: list[str] = []
        modified_ids: list[str] = []

        for j in latest_jobs:
            jid = j.source_job_id or j.id
            h = _job_content_hash(j)
            curr[jid] = h
            if jid not in prev:
                new_ids.append(jid)
            elif prev[jid] != h:
                modified_ids.append(jid)

        closed_ids = [jid for jid in prev if jid not in curr]
        diff = {"opened": new_ids, "modified": modified_ids, "closed": closed_ids}
        rec.known_job_hashes = curr
        rec.last_diff = diff
        rec.last_verified_at = datetime.now(timezone.utc).isoformat()
        return diff

    def recheck_permissions(self) -> dict[str, str]:
        """Periodically re-evaluate source permissions for all registered companies."""
        results: dict[str, str] = {}
        for dom, rec in self.companies.items():
            if rec.ats_provider and rec.ats_provider in ATS_ADAPTERS:
                gate = enforce_collection_permission(rec.ats_provider)
                rec.collection_allowed = gate["allowed"]
                rec.permission_status = gate["status"]
            else:
                gate = enforce_collection_permission("direct_employer")
                rec.collection_allowed = gate["allowed"]
                rec.permission_status = gate["status"]
            rec.last_verified_at = datetime.now(timezone.utc).isoformat()
            results[dom] = rec.permission_status
        return results

    def list_companies(self) -> list[dict[str, Any]]:
        return [c.model_dump() for c in self.companies.values()]
