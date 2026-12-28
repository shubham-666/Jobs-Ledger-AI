"""Section 1 — Global, India, and Professional Job Source Connectors.

- Working public APIs (zero keys): Remotive, Arbeitnow.
- Official key-authenticated APIs (auto-activate when env vars are set): Adzuna, Jooble, Careerjet, Reed, USAJOBS, EURES.
- Human-assisted / Partner-only handoff connectors (zero scraping): all 12 India portals, Wellfound, YC Work at a Startup, Dice, SEEK, Jora, JobStreet, Bayt, GulfTalent, LinkedIn, Indeed.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import quote_plus

import httpx

from app.global_discovery.permission_registry import (
    enforce_collection_permission,
    get_source_permission,
)
from app.global_discovery.schema import NormalizedJob, build_normalized_job


class BaseSourceConnector(ABC):
    source_id: str

    def missing_env_keys(self) -> list[str]:
        rec = get_source_permission(self.source_id)
        return [k for k in rec.env_keys_required if not os.environ.get(k)]

    def status(self) -> dict[str, Any]:
        rec = get_source_permission(self.source_id)
        missing = self.missing_env_keys()
        if not rec.collection_permission:
            state = "permission_pending"
        elif missing:
            state = "auth_required"
        else:
            state = "working"
        return {
            "source_id": self.source_id,
            "display_name": rec.display_name,
            "region": rec.region,
            "permission_status": rec.status.value,
            "connector_state": state,
            "missing_env_keys": missing,
        }

    def build_handoff_url(self, query: str, location: str = "") -> str | None:
        return None

    @abstractmethod
    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        """Convert API payload into NormalizedJob list."""

    def fetch(
        self,
        query: str,
        location: str = "",
        page: int = 1,
        client: httpx.Client | None = None,
        timeout: float = 12.0,
    ) -> list[NormalizedJob]:
        missing = self.missing_env_keys()
        has_token = len(missing) == 0 and bool(get_source_permission(self.source_id).env_keys_required)
        gate = enforce_collection_permission(self.source_id, has_partner_token=has_token)
        if not gate["allowed"]:
            raise PermissionError(f"{self.source_id}: {gate['reason']}")
        if missing:
            raise EnvironmentError(f"{self.source_id}: missing credentials {missing}")
        return self._fetch_impl(query, location, page, client=client, timeout=timeout)

    def _fetch_impl(
        self,
        query: str,
        location: str,
        page: int,
        client: httpx.Client | None,
        timeout: float,
    ) -> list[NormalizedJob]:
        raise NotImplementedError(f"{self.source_id} does not support live automated fetching")


class RemotiveConnector(BaseSourceConnector):
    source_id = "remotive"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(j.get("id", "")),
                title=j.get("title", ""),
                company=j.get("company_name", ""),
                application_url=j.get("url", ""),
                location=j.get("candidate_required_location") or "Remote",
                description=j.get("description", ""),
                raw_published_at=j.get("publication_date"),
                raw_salary=j.get("salary"),
                remote_flag=True,
                attribution="Remotive",
            )
            for j in (payload or {}).get("jobs", [])
        ]

    def _fetch_impl(self, query, location, page, client, timeout):
        own = client is None
        http = client or httpx.Client(timeout=timeout, follow_redirects=True)
        try:
            r = http.get("https://remotive.com/api/remote-jobs", params={"search": query, "limit": 25})
            r.raise_for_status()
            return self.parse_response(r.json())
        finally:
            if own:
                http.close()


class ArbeitnowConnector(BaseSourceConnector):
    source_id = "arbeitnow"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(j.get("slug", "")),
                title=j.get("title", ""),
                company=j.get("company_name", ""),
                application_url=j.get("url", ""),
                location=j.get("location", ""),
                description=j.get("description", ""),
                raw_published_at=j.get("created_at"),
                remote_flag=bool(j.get("remote")),
                attribution="Arbeitnow",
            )
            for j in (payload or {}).get("data", [])
        ]

    def _fetch_impl(self, query, location, page, client, timeout):
        own = client is None
        http = client or httpx.Client(timeout=timeout, follow_redirects=True)
        try:
            r = http.get("https://www.arbeitnow.com/api/job-board-api", params={"page": page})
            r.raise_for_status()
            return self.parse_response(r.json())
        finally:
            if own:
                http.close()


class AdzunaConnector(BaseSourceConnector):
    source_id = "adzuna"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        for j in (payload or {}).get("results", []):
            sal = None
            if j.get("salary_min") or j.get("salary_max"):
                sal = f"${j.get('salary_min', '')} - ${j.get('salary_max', '')}"
            jobs.append(build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(j.get("id", "")),
                title=j.get("title", ""),
                company=(j.get("company") or {}).get("display_name", ""),
                application_url=j.get("redirect_url", ""),
                location=(j.get("location") or {}).get("display_name", ""),
                description=j.get("description", ""),
                raw_published_at=j.get("created"),
                raw_salary=sal,
                attribution="Adzuna",
            ))
        return jobs

    def _fetch_impl(self, query, location, page, client, timeout):
        app_id = os.environ["ADZUNA_APP_ID"]
        app_key = os.environ["ADZUNA_APP_KEY"]
        cc = "in" if "india" in location.lower() else "us"
        own = client is None
        http = client or httpx.Client(timeout=timeout, follow_redirects=True)
        try:
            r = http.get(
                f"https://api.adzuna.com/v1/api/jobs/{cc}/search/{page}",
                params={"app_id": app_id, "app_key": app_key, "what": query, "results_per_page": 20},
            )
            r.raise_for_status()
            return self.parse_response(r.json())
        finally:
            if own:
                http.close()


class JoobleConnector(BaseSourceConnector):
    source_id = "jooble"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(j.get("id", "")),
                title=j.get("title", ""),
                company=j.get("company", ""),
                application_url=j.get("link", ""),
                location=j.get("location", ""),
                description=j.get("snippet", ""),
                raw_published_at=j.get("updated"),
                raw_salary=j.get("salary"),
                attribution="Jooble",
            )
            for j in (payload or {}).get("jobs", [])
        ]

    def _fetch_impl(self, query, location, page, client, timeout):
        key = os.environ["JOOBLE_API_KEY"]
        own = client is None
        http = client or httpx.Client(timeout=timeout, follow_redirects=True)
        try:
            r = http.post(
                f"https://jooble.org/api/{key}",
                json={"keywords": query, "location": location, "page": page},
            )
            r.raise_for_status()
            return self.parse_response(r.json())
        finally:
            if own:
                http.close()


class USAJOBSConnector(BaseSourceConnector):
    source_id = "usajobs"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        items = ((payload or {}).get("SearchResult") or {}).get("SearchResultItems", [])
        jobs: list[NormalizedJob] = []
        for wrap in items:
            d = wrap.get("MatchedObjectDescriptor") or {}
            rem = d.get("PositionRemuneration") or []
            sal = None
            if rem:
                sal = f"${rem[0].get('MinimumRange', '')} - ${rem[0].get('MaximumRange', '')}"
            locs = [l.get("LocationName", "") for l in d.get("PositionLocation", [])]
            jobs.append(build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(d.get("PositionID", "")),
                title=d.get("PositionTitle", ""),
                company=d.get("OrganizationName", "US Federal Government"),
                application_url=d.get("PositionURI", ""),
                location=", ".join(locs[:2]),
                description=d.get("QualificationSummary", ""),
                raw_published_at=d.get("PublicationStartDate"),
                raw_salary=sal,
                attribution="USAJOBS",
            ))
        return jobs

    def _fetch_impl(self, query, location, page, client, timeout):
        own = client is None
        http = client or httpx.Client(timeout=timeout, follow_redirects=True)
        try:
            r = http.get(
                "https://data.usajobs.gov/api/search",
                params={"Keyword": query, "LocationName": location, "Page": page, "ResultsPerPage": 20},
                headers={
                    "Authorization-Key": os.environ["USAJOBS_API_KEY"],
                    "User-Agent": os.environ["USAJOBS_USER_AGENT"],
                },
            )
            r.raise_for_status()
            return self.parse_response(r.json())
        finally:
            if own:
                http.close()


class ReedConnector(BaseSourceConnector):
    source_id = "reed"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(j.get("jobId", "")),
                title=j.get("jobTitle", ""),
                company=j.get("employerName", ""),
                application_url=j.get("jobUrl", ""),
                location=j.get("locationName", "UK"),
                description=j.get("jobDescription", ""),
                raw_published_at=j.get("date"),
                raw_salary=f"£{j.get('minimumSalary', '')} - £{j.get('maximumSalary', '')}" if j.get("minimumSalary") else None,
                attribution="Reed (UK)",
            )
            for j in (payload or {}).get("results", [])
        ]


class CareerjetConnector(BaseSourceConnector):
    source_id = "careerjet"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(j.get("url", "")),
                title=j.get("title", ""),
                company=j.get("company", ""),
                application_url=j.get("url", ""),
                location=j.get("locations", ""),
                description=j.get("description", ""),
                raw_published_at=j.get("date"),
                raw_salary=j.get("salary"),
                attribution="Careerjet",
            )
            for j in (payload or {}).get("jobs", [])
        ]


class EURESConnector(BaseSourceConnector):
    source_id = "eures"

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.source_id,
                source_job_id=str(j.get("id", "")),
                title=j.get("title", ""),
                company=j.get("employer", ""),
                application_url=j.get("url", ""),
                location=j.get("location", "EU"),
                description=j.get("description", ""),
                raw_published_at=j.get("published_at"),
                attribution="EURES (EU)",
            )
            for j in (payload or {}).get("jobs", [])
        ]


class HandoffConnector(BaseSourceConnector):
    """Compliant human-assisted handoff connector (zero scraping, builds official search links)."""

    def __init__(self, source_id: str, url_template: str):
        self.source_id = source_id
        self.url_template = url_template

    def build_handoff_url(self, query: str, location: str = "") -> str:
        return self.url_template.format(q=quote_plus(query or ""), l=quote_plus(location or ""))

    def parse_response(self, payload: Any) -> list[NormalizedJob]:
        return []


_HANDOFF_TEMPLATES: dict[str, str] = {
    # India (12)
    "naukri": "https://www.naukri.com/jobs-in-india?k={q}&jobAge=1",
    "foundit": "https://www.foundit.in/srp/results?query={q}&locations={l}",
    "instahyre": "https://www.instahyre.com/search-jobs/?q={q}",
    "hirist": "https://www.hirist.tech/search?query={q}",
    "cutshort": "https://cutshort.io/jobs?q={q}",
    "iimjobs": "https://www.iimjobs.com/search/{q}-jobs",
    "internshala": "https://internshala.com/jobs/keywords-{q}/",
    "freshersworld": "https://www.freshersworld.com/jobs/jobsearch/{q}-jobs",
    "timesjobs": "https://www.timesjobs.com/candidate/job-search.html?searchType=personalizedSearch&txtKeywords={q}",
    "shine": "https://www.shine.com/job-search/{q}-jobs",
    "apna": "https://apna.co/jobs?q={q}",
    "ncs": "https://www.ncs.gov.in/Pages/Search.aspx?q={q}",
    # Global (8 handoff)
    "wellfound": "https://wellfound.com/jobs?query={q}",
    "yc_workatastartup": "https://www.workatastartup.com/jobs?query={q}",
    "dice": "https://www.dice.com/jobs?q={q}&location={l}",
    "seek": "https://www.seek.com.au/{q}-jobs",
    "jora": "https://au.jora.com/j?q={q}&l={l}",
    "jobstreet": "https://www.jobstreet.com.sg/{q}-jobs",
    "bayt": "https://www.bayt.com/en/international/jobs/{q}-jobs/",
    "gulftalent": "https://www.gulftalent.com/jobs/search?keyword={q}",
    # Professional (2)
    "linkedin": "https://www.linkedin.com/jobs/search/?keywords={q}&location={l}&f_TPR=r86400",
    "indeed": "https://www.indeed.com/jobs?q={q}&l={l}&fromage=1",
}

CONNECTOR_REGISTRY: dict[str, BaseSourceConnector] = {
    "remotive": RemotiveConnector(),
    "arbeitnow": ArbeitnowConnector(),
    "adzuna": AdzunaConnector(),
    "jooble": JoobleConnector(),
    "careerjet": CareerjetConnector(),
    "reed": ReedConnector(),
    "usajobs": USAJOBSConnector(),
    "eures": EURESConnector(),
    **{sid: HandoffConnector(sid, tpl) for sid, tpl in _HANDOFF_TEMPLATES.items()},
}
