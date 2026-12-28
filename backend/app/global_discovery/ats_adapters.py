"""Section 2 — Official ATS Adapters (15 Providers).

Uses documented public APIs / XML / RSS feeds for public boards and strict
authorized-partner gating + URL/tenant detection for enterprise ATS portals.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urlparse

import httpx

from app.global_discovery.permission_registry import enforce_collection_permission
from app.global_discovery.schema import NormalizedJob, build_normalized_job


class BaseATSAdapter(ABC):
    provider_id: str
    display_name: str
    url_patterns: tuple[str, ...] = ()

    @abstractmethod
    def detect_board_from_url(self, url: str) -> str | None:
        """Return board/tenant slug if URL belongs to this ATS, else None."""

    @abstractmethod
    def build_endpoint(self, board_id: str) -> str | None:
        """Return documented public endpoint URL if supported, else None."""

    @abstractmethod
    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        """Parse API/XML/RSS payload into NormalizedJob list."""

    def fetch_jobs(
        self,
        board_id: str,
        company_name: str = "",
        client: httpx.Client | None = None,
        has_partner_token: bool = False,
        timeout: float = 12.0,
    ) -> list[NormalizedJob]:
        gate = enforce_collection_permission(self.provider_id, has_partner_token=has_partner_token)
        if not gate["allowed"]:
            raise PermissionError(f"{self.provider_id}: {gate['reason']}")
        url = self.build_endpoint(board_id)
        if not url:
            raise ValueError(f"{self.provider_id}: no public endpoint configured for board={board_id}")
        own_client = client is None
        http = client or httpx.Client(timeout=timeout, follow_redirects=True)
        try:
            resp = http.get(url, headers={"User-Agent": "CareerPilot-AI/2.0 (+compliant-ats-connector)"})
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "").lower()
            if "xml" in ctype or "rss" in ctype or url.endswith((".xml", ".rss")):
                return self.parse_payload(resp.text, board_id, company_name)
            return self.parse_payload(resp.json(), board_id, company_name)
        finally:
            if own_client:
                http.close()


class GreenhouseAdapter(BaseATSAdapter):
    provider_id = "greenhouse"
    display_name = "Greenhouse"
    url_patterns = ("boards.greenhouse.io", "job-boards.greenhouse.io")

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"(?:job-)?boards\.greenhouse\.io/([a-zA-Z0-9_-]+)", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://boards-api.greenhouse.io/v1/boards/{board_id}/jobs?content=true"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        for item in (payload or {}).get("jobs", []):
            loc = (item.get("location") or {}).get("name", "") if isinstance(item.get("location"), dict) else ""
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("id", "")),
                title=item.get("title", ""),
                company=company_name or board_id,
                application_url=item.get("absolute_url", ""),
                location=loc,
                description=item.get("content", ""),
                raw_published_at=item.get("updated_at") or item.get("first_published"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Greenhouse ({board_id})",
            ))
        return jobs


class LeverAdapter(BaseATSAdapter):
    provider_id = "lever"
    display_name = "Lever"
    url_patterns = ("jobs.lever.co", "jobs.eu.lever.co")

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"jobs(?:\.eu)?\.lever\.co/([a-zA-Z0-9_-]+)", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://api.lever.co/v0/postings/{board_id}?mode=json"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        items = payload if isinstance(payload, list) else (payload or {}).get("data", [])
        jobs: list[NormalizedJob] = []
        for item in items:
            cats = item.get("categories") or {}
            loc = cats.get("location", "")
            workplace = item.get("workplaceType", "")
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("id", "")),
                title=item.get("text", ""),
                company=company_name or board_id,
                application_url=item.get("hostedUrl") or item.get("applyUrl", ""),
                location=f"{loc} ({workplace})".strip() if workplace else loc,
                description=item.get("descriptionPlain") or item.get("description", ""),
                raw_published_at=item.get("createdAt"),
                remote_flag=("remote" in str(workplace).lower()),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Lever ({board_id})",
            ))
        return jobs


class AshbyAdapter(BaseATSAdapter):
    provider_id = "ashby"
    display_name = "Ashby"
    url_patterns = ("jobs.ashbyhq.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"jobs\.ashbyhq\.com/([a-zA-Z0-9_-]+)", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://api.ashbyhq.com/posting-api/job-board/{board_id}"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        for item in (payload or {}).get("jobs", []):
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("id", "")),
                title=item.get("title", ""),
                company=company_name or board_id,
                application_url=item.get("jobUrl") or item.get("applyUrl", ""),
                location=item.get("location", ""),
                description=item.get("descriptionPlain") or item.get("descriptionHtml", ""),
                raw_published_at=item.get("publishedAt"),
                remote_flag=bool(item.get("isRemote")),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Ashby ({board_id})",
            ))
        return jobs


class SmartRecruitersAdapter(BaseATSAdapter):
    provider_id = "smartrecruiters"
    display_name = "SmartRecruiters"
    url_patterns = ("jobs.smartrecruiters.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"jobs\.smartrecruiters\.com/([a-zA-Z0-9_-]+)", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://api.smartrecruiters.com/v1/companies/{board_id}/postings"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        for item in (payload or {}).get("content", []):
            loc_obj = item.get("location") or {}
            loc = ", ".join(p for p in (loc_obj.get("city"), loc_obj.get("country")) if p)
            comp = (item.get("company") or {}).get("name") or company_name or board_id
            jid = str(item.get("id", ""))
            url = item.get("ref") or f"https://jobs.smartrecruiters.com/{board_id}/{jid}"
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=jid,
                title=item.get("name", ""),
                company=comp,
                application_url=url,
                location=loc,
                description=item.get("jobAd", {}).get("sections", {}).get("jobDescription", {}).get("text", ""),
                raw_published_at=item.get("releasedDate"),
                remote_flag=bool(loc_obj.get("remote")),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"SmartRecruiters ({board_id})",
            ))
        return jobs


class WorkableAdapter(BaseATSAdapter):
    provider_id = "workable"
    display_name = "Workable"
    url_patterns = ("apply.workable.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"apply\.workable\.com/([a-zA-Z0-9_-]+)", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://apply.workable.com/api/v1/widget/accounts/{board_id}"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        for item in (payload or {}).get("jobs", []):
            loc = ", ".join(p for p in (item.get("city"), item.get("country")) if p)
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("shortcode", "")),
                title=item.get("title", ""),
                company=company_name or board_id,
                application_url=item.get("url") or f"https://apply.workable.com/{board_id}/j/{item.get('shortcode', '')}/",
                location=loc,
                description=item.get("description", ""),
                raw_published_at=item.get("published_on"),
                remote_flag=bool(item.get("telecommuting")),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Workable ({board_id})",
            ))
        return jobs


class RecruiteeAdapter(BaseATSAdapter):
    provider_id = "recruitee"
    display_name = "Recruitee"
    url_patterns = (".recruitee.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"https?://([a-zA-Z0-9_-]+)\.recruitee\.com", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://{board_id}.recruitee.com/api/offers/"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        for item in (payload or {}).get("offers", []):
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("id", "")),
                title=item.get("title", ""),
                company=item.get("company_name") or company_name or board_id,
                application_url=item.get("careers_apply_url") or item.get("careers_url", ""),
                location=item.get("location", ""),
                description=item.get("description", ""),
                raw_published_at=item.get("published_at"),
                remote_flag=bool(item.get("remote")),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Recruitee ({board_id})",
            ))
        return jobs


class PersonioAdapter(BaseATSAdapter):
    provider_id = "personio"
    display_name = "Personio"
    url_patterns = (".jobs.personio.de", ".jobs.personio.com")

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"https?://([a-zA-Z0-9_-]+)\.jobs\.personio\.(?:de|com)", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://{board_id}.jobs.personio.de/xml"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        root = ET.fromstring(str(payload))
        for pos in root.findall(".//position"):
            jid = pos.findtext("id") or ""
            title = pos.findtext("name") or ""
            office = pos.findtext("office") or ""
            created = pos.findtext("createdAt")
            desc_parts = [d.findtext("value") or "" for d in pos.findall(".//jobDescription")]
            url = f"https://{board_id}.jobs.personio.de/job/{jid}"
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=jid,
                title=title,
                company=company_name or board_id,
                application_url=url,
                location=office,
                description=" ".join(desc_parts),
                raw_published_at=created,
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Personio ({board_id})",
            ))
        return jobs


class TeamtailorAdapter(BaseATSAdapter):
    provider_id = "teamtailor"
    display_name = "Teamtailor"
    url_patterns = (".teamtailor.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"https?://([a-zA-Z0-9_-]+)\.teamtailor\.com", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://{board_id}.teamtailor.com/jobs.rss"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        root = ET.fromstring(str(payload))
        for item in root.findall(".//item"):
            link = item.findtext("link") or ""
            guid = item.findtext("guid") or link
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=guid,
                title=item.findtext("title") or "",
                company=company_name or board_id,
                application_url=link,
                location=item.findtext("location") or "",
                description=item.findtext("description") or "",
                raw_published_at=item.findtext("pubDate"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Teamtailor ({board_id})",
            ))
        return jobs


class BreezyHRAdapter(BaseATSAdapter):
    provider_id = "breezyhr"
    display_name = "Breezy HR"
    url_patterns = (".breezy.hr",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"https?://([a-zA-Z0-9_-]+)\.breezy\.hr", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://{board_id}.breezy.hr/json"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        items = payload if isinstance(payload, list) else (payload or {}).get("positions", [])
        jobs: list[NormalizedJob] = []
        for item in items:
            loc_obj = item.get("location") or {}
            loc = loc_obj.get("name", "") if isinstance(loc_obj, dict) else str(loc_obj)
            comp = (item.get("company") or {}).get("name") or company_name or board_id
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("id", "")),
                title=item.get("name", ""),
                company=comp,
                application_url=item.get("url", ""),
                location=loc,
                description=item.get("description", ""),
                raw_published_at=item.get("published_date"),
                remote_flag=bool(loc_obj.get("is_remote")) if isinstance(loc_obj, dict) else False,
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Breezy HR ({board_id})",
            ))
        return jobs


class RipplingAdapter(BaseATSAdapter):
    provider_id = "rippling"
    display_name = "Rippling"
    url_patterns = ("ats.rippling.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"ats\.rippling\.com/([a-zA-Z0-9_-]+)", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str:
        return f"https://api.rippling.com/platform/api/ats/v1/board/{board_id}/jobs"

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        items = payload if isinstance(payload, list) else (payload or {}).get("items", (payload or {}).get("jobs", []))
        jobs: list[NormalizedJob] = []
        for item in items:
            loc = item.get("workLocation", {}).get("label", "") if isinstance(item.get("workLocation"), dict) else str(item.get("location", ""))
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("uuid") or item.get("id", "")),
                title=item.get("name") or item.get("title", ""),
                company=company_name or board_id,
                application_url=item.get("url", ""),
                location=loc,
                description=item.get("description", ""),
                raw_published_at=item.get("createdOn") or item.get("published_at"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Rippling ({board_id})",
            ))
        return jobs


class WorkdayAdapter(BaseATSAdapter):
    provider_id = "workday"
    display_name = "Workday"
    url_patterns = (".myworkdayjobs.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        host = (urlparse(url or "").hostname or "").lower()
        return host.split(".")[0] if "myworkdayjobs.com" in host else None

    def build_endpoint(self, board_id: str) -> str | None:
        return None  # Tenant-specific CXS URL; requires per-employer authorization

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        jobs: list[NormalizedJob] = []
        for item in (payload or {}).get("jobPostings", []):
            jobs.append(build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(item.get("bulletFields", [""])[0] or item.get("externalPath", "")),
                title=item.get("title", ""),
                company=company_name or board_id,
                application_url=item.get("url") or f"https://{board_id}.myworkdayjobs.com{item.get('externalPath', '')}",
                location=item.get("locationsText", ""),
                description=item.get("description", ""),
                raw_published_at=item.get("postedOn"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Workday ({board_id})",
            ))
        return jobs


class ICIMSAdapter(BaseATSAdapter):
    provider_id = "icims"
    display_name = "iCIMS"
    url_patterns = (".icims.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        m = re.search(r"https?://([a-zA-Z0-9_-]+)\.icims\.com", url or "")
        return m.group(1) if m else None

    def build_endpoint(self, board_id: str) -> str | None:
        return None

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(j.get("id", "")),
                title=j.get("title", ""),
                company=company_name or board_id,
                application_url=j.get("url", ""),
                location=j.get("location", ""),
                description=j.get("description", ""),
                raw_published_at=j.get("posted_date"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"iCIMS ({board_id})",
            )
            for j in (payload or {}).get("jobs", [])
        ]


class SAPSuccessFactorsAdapter(BaseATSAdapter):
    provider_id = "successfactors"
    display_name = "SAP SuccessFactors"
    url_patterns = ("successfactors.com", "successfactors.eu")

    def detect_board_from_url(self, url: str) -> str | None:
        host = (urlparse(url or "").hostname or "").lower()
        return host.split(".")[0] if "successfactors." in host else None

    def build_endpoint(self, board_id: str) -> str | None:
        return None

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(j.get("jobReqId", "")),
                title=j.get("title", ""),
                company=company_name or board_id,
                application_url=j.get("url", ""),
                location=j.get("location", ""),
                description=j.get("description", ""),
                raw_published_at=j.get("postedDate"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"SAP SuccessFactors ({board_id})",
            )
            for j in (payload or {}).get("jobs", [])
        ]


class OracleTaleoAdapter(BaseATSAdapter):
    provider_id = "taleo"
    display_name = "Oracle Taleo"
    url_patterns = ("taleo.net",)

    def detect_board_from_url(self, url: str) -> str | None:
        host = (urlparse(url or "").hostname or "").lower()
        return host.split(".")[0] if "taleo.net" in host else None

    def build_endpoint(self, board_id: str) -> str | None:
        return None

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(j.get("contestNumber", j.get("id", ""))),
                title=j.get("title", ""),
                company=company_name or board_id,
                application_url=j.get("url", ""),
                location=j.get("location", ""),
                description=j.get("description", ""),
                raw_published_at=j.get("postedDate"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Oracle Taleo ({board_id})",
            )
            for j in (payload or {}).get("jobs", [])
        ]


class CornerstoneAdapter(BaseATSAdapter):
    provider_id = "cornerstone"
    display_name = "Cornerstone OnDemand"
    url_patterns = ("csod.com",)

    def detect_board_from_url(self, url: str) -> str | None:
        host = (urlparse(url or "").hostname or "").lower()
        return host.split(".")[0] if "csod.com" in host else None

    def build_endpoint(self, board_id: str) -> str | None:
        return None

    def parse_payload(self, payload: Any, board_id: str, company_name: str = "") -> list[NormalizedJob]:
        return [
            build_normalized_job(
                source_id=self.provider_id,
                source_job_id=str(j.get("id", "")),
                title=j.get("title", ""),
                company=company_name or board_id,
                application_url=j.get("url", ""),
                location=j.get("location", ""),
                description=j.get("description", ""),
                raw_published_at=j.get("postedDate"),
                ats_provider=self.provider_id,
                is_direct_employer=True,
                attribution=f"Cornerstone ({board_id})",
            )
            for j in (payload or {}).get("jobs", [])
        ]


ATS_ADAPTERS: dict[str, BaseATSAdapter] = {
    a.provider_id: a
    for a in (
        GreenhouseAdapter(),
        LeverAdapter(),
        AshbyAdapter(),
        SmartRecruitersAdapter(),
        WorkableAdapter(),
        RecruiteeAdapter(),
        PersonioAdapter(),
        TeamtailorAdapter(),
        BreezyHRAdapter(),
        RipplingAdapter(),
        WorkdayAdapter(),
        ICIMSAdapter(),
        SAPSuccessFactorsAdapter(),
        OracleTaleoAdapter(),
        CornerstoneAdapter(),
    )
}


def detect_ats_and_board(url: str) -> dict[str, Any]:
    """Identify which of the 15 supported ATS providers hosts the given URL."""
    for provider_id, adapter in ATS_ADAPTERS.items():
        board = adapter.detect_board_from_url(url)
        if board:
            gate = enforce_collection_permission(provider_id)
            return {
                "detected": True,
                "ats_provider": provider_id,
                "display_name": adapter.display_name,
                "board_id": board,
                "public_endpoint": adapter.build_endpoint(board),
                "collection_allowed": gate["allowed"],
                "permission_status": gate["status"],
            }
    return {
        "detected": False,
        "ats_provider": None,
        "display_name": None,
        "board_id": None,
        "public_endpoint": None,
        "collection_allowed": False,
        "permission_status": "DIRECT_OR_UNKNOWN",
    }
