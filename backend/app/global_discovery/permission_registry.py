"""Section 4 — Source Permission Registry.

Maintains explicit compliance, API, terms, robots, attribution, and automation rules
for every India, Global, Professional, and ATS source. Defaults unknown sources to
PERMISSION_UNKNOWN so automated collection/submission can never proceed without review.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class SourcePermissionStatus(str, Enum):
    OFFICIAL_API_ALLOWED = "OFFICIAL_API_ALLOWED"
    AUTHORIZED_PARTNER_ONLY = "AUTHORIZED_PARTNER_ONLY"
    OFFICIAL_AUTOMATION_ALLOWED = "OFFICIAL_AUTOMATION_ALLOWED"
    EMPLOYER_PORTAL_AUTOMATION_ALLOWED = "EMPLOYER_PORTAL_AUTOMATION_ALLOWED"
    HUMAN_ASSISTED_ONLY = "HUMAN_ASSISTED_ONLY"
    AUTOMATION_PROHIBITED = "AUTOMATION_PROHIBITED"
    PERMISSION_UNKNOWN = "PERMISSION_UNKNOWN"


class SourcePermissionRecord(BaseModel):
    source_id: str
    display_name: str
    region: str  # india, global, professional, ats, direct_employer
    category: str  # job_board, aggregator, professional_network, ats, career_site
    status: SourcePermissionStatus
    api_available: bool
    api_docs_url: str | None = None
    auth_requirements: str
    terms_url: str
    robots_policy: str
    commercial_reuse_permission: str
    collection_permission: bool
    browser_automation_permission: bool
    application_submission_permission: bool
    rate_limit_per_min: int = Field(default=30, ge=1)
    attribution_requirements: str
    last_permission_review_date: str
    env_keys_required: list[str] = Field(default_factory=list)


_REVIEW_DATE = "2026-12-28"


def _india_handoff(source_id: str, name: str, terms_url: str, note: str = "No public scraping permitted; use official partner API or human-assisted handoff.") -> SourcePermissionRecord:
    return SourcePermissionRecord(
        source_id=source_id,
        display_name=name,
        region="india",
        category="job_board",
        status=SourcePermissionStatus.HUMAN_ASSISTED_ONLY,
        api_available=False,
        auth_requirements="Official partner agreement required for API access",
        terms_url=terms_url,
        robots_policy="Restrictive — automated scraping prohibited",
        commercial_reuse_permission="Not granted without written agreement",
        collection_permission=False,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=5,
        attribution_requirements=f"Link back to {name} listing",
        last_permission_review_date=_REVIEW_DATE,
    )


def _global_api(
    source_id: str,
    name: str,
    api_docs_url: str,
    terms_url: str,
    auth_requirements: str,
    env_keys: list[str],
    rate_limit: int = 30,
    attribution: str = "Display source name and canonical job URL",
    status: SourcePermissionStatus = SourcePermissionStatus.OFFICIAL_API_ALLOWED,
) -> SourcePermissionRecord:
    return SourcePermissionRecord(
        source_id=source_id,
        display_name=name,
        region="global",
        category="aggregator",
        status=status,
        api_available=True,
        api_docs_url=api_docs_url,
        auth_requirements=auth_requirements,
        terms_url=terms_url,
        robots_policy="API access preferred; follow documented rate limits",
        commercial_reuse_permission="Allowed per API terms with attribution",
        collection_permission=True,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=rate_limit,
        attribution_requirements=attribution,
        last_permission_review_date=_REVIEW_DATE,
        env_keys_required=env_keys,
    )


def _global_handoff(source_id: str, name: str, terms_url: str, status: SourcePermissionStatus = SourcePermissionStatus.HUMAN_ASSISTED_ONLY) -> SourcePermissionRecord:
    return SourcePermissionRecord(
        source_id=source_id,
        display_name=name,
        region="global",
        category="job_board",
        status=status,
        api_available=False,
        auth_requirements="Official partner agreement or user session required",
        terms_url=terms_url,
        robots_policy="Restrictive — automated scraping prohibited",
        commercial_reuse_permission="Not granted without written agreement",
        collection_permission=False,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=5,
        attribution_requirements=f"Link back to {name} listing",
        last_permission_review_date=_REVIEW_DATE,
    )


def _ats_public(
    source_id: str,
    name: str,
    api_docs_url: str,
    terms_url: str,
    rate_limit: int = 60,
    portal_submit: bool = False,
) -> SourcePermissionRecord:
    return SourcePermissionRecord(
        source_id=source_id,
        display_name=name,
        region="ats",
        category="ats",
        status=SourcePermissionStatus.OFFICIAL_API_ALLOWED,
        api_available=True,
        api_docs_url=api_docs_url,
        auth_requirements="None for documented public job board endpoints",
        terms_url=terms_url,
        robots_policy="Permitted via documented public board feed/API",
        commercial_reuse_permission="Allowed for job discovery with employer attribution",
        collection_permission=True,
        browser_automation_permission=portal_submit,
        application_submission_permission=portal_submit,
        rate_limit_per_min=rate_limit,
        attribution_requirements=f"Direct link to official employer {name} posting",
        last_permission_review_date=_REVIEW_DATE,
    )


def _ats_enterprise(source_id: str, name: str, terms_url: str, api_docs_url: str | None = None) -> SourcePermissionRecord:
    return SourcePermissionRecord(
        source_id=source_id,
        display_name=name,
        region="ats",
        category="ats",
        status=SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY,
        api_available=True,
        api_docs_url=api_docs_url,
        auth_requirements="Employer tenant authorization or documented public feed per customer",
        terms_url=terms_url,
        robots_policy="Follow per-tenant robots.txt and employer career terms",
        commercial_reuse_permission="Per employer/tenant agreement",
        collection_permission=False,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=20,
        attribution_requirements=f"Direct link to official employer {name} posting",
        last_permission_review_date=_REVIEW_DATE,
    )


_RECORDS: list[SourcePermissionRecord] = [
    # --- India (12) ---
    _india_handoff("naukri", "Naukri", "https://www.naukri.com/termsconditions"),
    _india_handoff("foundit", "Foundit (Monster India)", "https://www.foundit.in/info/terms-of-use"),
    _india_handoff("instahyre", "Instahyre", "https://www.instahyre.com/terms/"),
    _india_handoff("hirist", "Hirist", "https://www.hirist.tech/terms"),
    _india_handoff("cutshort", "Cutshort", "https://cutshort.io/terms"),
    _india_handoff("iimjobs", "IIMJobs", "https://www.iimjobs.com/terms"),
    _india_handoff("internshala", "Internshala", "https://internshala.com/terms"),
    _india_handoff("freshersworld", "Freshersworld", "https://www.freshersworld.com/terms"),
    _india_handoff("timesjobs", "TimesJobs", "https://www.timesjobs.com/terms-and-conditions"),
    _india_handoff("shine", "Shine", "https://www.shine.com/termsandconditions/"),
    _india_handoff("apna", "Apna", "https://apna.co/terms-of-service"),
    _india_handoff("ncs", "National Career Service (India)", "https://www.ncs.gov.in/pages/terms-and-conditions.aspx"),

    # --- Global (16) ---
    _global_api("adzuna", "Adzuna", "https://developer.adzuna.com/docs/search", "https://developer.adzuna.com/terms", "App ID + App Key", ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"], 25),
    _global_api("jooble", "Jooble", "https://jooble.org/api/about", "https://jooble.org/info/terms", "API Key", ["JOOBLE_API_KEY"], 20),
    _global_api("careerjet", "Careerjet", "https://www.careerjet.com/partners/api/", "https://www.careerjet.com/legal/terms", "Affiliate ID / API Key", ["CAREERJET_API_KEY"], 20),
    _global_api("reed", "Reed (UK)", "https://www.reed.co.uk/developers/jobseeker", "https://www.reed.co.uk/terms", "Basic Auth API Key", ["REED_API_KEY"], 30),
    _global_api("usajobs", "USAJOBS", "https://developer.usajobs.gov/", "https://www.usajobs.gov/Help/faq/search/api/", "Authorization-Key + User-Agent", ["USAJOBS_API_KEY", "USAJOBS_USER_AGENT"], 30),
    _global_api("arbeitnow", "Arbeitnow", "https://www.arbeitnow.com/blog/job-board-api", "https://www.arbeitnow.com/terms", "None (public JSON API)", [], 30, "Link to Arbeitnow job URL"),
    _global_api("remotive", "Remotive", "https://remotive.com/api/remote-jobs", "https://remotive.com/api-documentation", "None (public JSON API, attribution required)", [], 20, "Link back to Remotive as required by API docs"),
    _global_handoff("wellfound", "Wellfound", "https://wellfound.com/terms"),
    _global_handoff("yc_workatastartup", "Y Combinator Work at a Startup", "https://www.workatastartup.com/terms"),
    _global_handoff("dice", "Dice", "https://www.dice.com/about/terms-and-conditions"),
    _global_api("eures", "EURES (EU)", "https://ec.europa.eu/eures/portal/jv-se/home", "https://ec.europa.eu/info/legal-notice_en", "Official partner/open data registration", ["EURES_API_KEY"], 15, status=SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY),
    _global_handoff("seek", "SEEK (AU/NZ)", "https://www.seek.com.au/terms", SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY),
    _global_handoff("jora", "Jora", "https://au.jora.com/terms"),
    _global_handoff("jobstreet", "JobStreet (SEA)", "https://www.jobstreet.com.sg/terms", SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY),
    _global_handoff("bayt", "Bayt (MENA)", "https://www.bayt.com/en/terms-of-use/"),
    _global_handoff("gulftalent", "GulfTalent (MENA)", "https://www.gulftalent.com/home/terms.html"),

    # --- Professional Platforms (2) ---
    SourcePermissionRecord(
        source_id="linkedin",
        display_name="LinkedIn",
        region="professional",
        category="professional_network",
        status=SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY,
        api_available=True,
        api_docs_url="https://learn.microsoft.com/en-us/linkedin/talent/",
        auth_requirements="Official LinkedIn Partner API OAuth approval required",
        terms_url="https://www.linkedin.com/legal/user-agreement",
        robots_policy="Strict — automated scraping/bots explicitly prohibited",
        commercial_reuse_permission="Prohibited without partner agreement",
        collection_permission=False,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=5,
        attribution_requirements="LinkedIn branding & direct URL",
        last_permission_review_date=_REVIEW_DATE,
        env_keys_required=["LINKEDIN_PARTNER_TOKEN"],
    ),
    SourcePermissionRecord(
        source_id="indeed",
        display_name="Indeed",
        region="professional",
        category="aggregator",
        status=SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY,
        api_available=True,
        api_docs_url="https://docs.indeed.com/",
        auth_requirements="Official Indeed Partner OAuth required",
        terms_url="https://www.indeed.com/legal",
        robots_policy="Strict — automated scraping explicitly prohibited",
        commercial_reuse_permission="Prohibited without partner agreement",
        collection_permission=False,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=5,
        attribution_requirements="Indeed attribution & canonical employer URL",
        last_permission_review_date=_REVIEW_DATE,
        env_keys_required=["INDEED_PARTNER_TOKEN"],
    ),

    # --- Official ATS Platforms (15) ---
    _ats_public("greenhouse", "Greenhouse", "https://developers.greenhouse.io/job-board.html", "https://www.greenhouse.com/legal/terms-of-service", 60, portal_submit=True),
    _ats_public("lever", "Lever", "https://github.com/lever/postings-api", "https://www.lever.co/terms-of-use/", 60, portal_submit=True),
    _ats_public("ashby", "Ashby", "https://developers.ashbyhq.com/docs/public-job-posting-api", "https://www.ashbyhq.com/terms", 60, portal_submit=True),
    _ats_public("smartrecruiters", "SmartRecruiters", "https://developers.smartrecruiters.com/docs/posting-api", "https://www.smartrecruiters.com/legal/general-terms-of-use/", 40, portal_submit=False),
    _ats_public("workable", "Workable", "https://workable.readme.io/reference/job-board", "https://www.workable.com/terms", 40, portal_submit=False),
    _ats_public("recruitee", "Recruitee", "https://docs.recruitee.com/reference/offers", "https://recruitee.com/terms", 40, portal_submit=False),
    _ats_public("personio", "Personio", "https://developer.personio.de/docs/retrieving-open-job-positions", "https://www.personio.com/terms/", 30, portal_submit=False),
    _ats_public("teamtailor", "Teamtailor", "https://docs.teamtailor.com/", "https://www.teamtailor.com/en/terms/", 30, portal_submit=False),
    _ats_public("breezyhr", "Breezy HR", "https://developer.breezy.hr/", "https://breezy.hr/terms", 30, portal_submit=False),
    _ats_public("rippling", "Rippling", "https://developer.rippling.com/", "https://www.rippling.com/terms-of-service", 30, portal_submit=False),
    _ats_enterprise("workday", "Workday", "https://www.workday.com/en-us/legal/terms-of-service.html", "https://community.workday.com/sites/default/files/file-hosting/productionapi/index.html"),
    _ats_enterprise("icims", "iCIMS", "https://www.icims.com/legal/terms-of-use/", "https://developer-community.icims.com/"),
    _ats_enterprise("successfactors", "SAP SuccessFactors", "https://www.sap.com/about/legal/terms-of-use.html", "https://api.sap.com/"),
    _ats_enterprise("taleo", "Oracle Taleo", "https://www.oracle.com/legal/terms.html", "https://docs.oracle.com/en/cloud/saas/talent-management/"),
    _ats_enterprise("cornerstone", "Cornerstone OnDemand", "https://www.cornerstoneondemand.com/terms/", "https://developer.cornerstoneondemand.com/"),

    # --- Direct Employer Career Websites ---
    SourcePermissionRecord(
        source_id="direct_employer",
        display_name="Direct Employer Career Websites",
        region="direct_employer",
        category="career_site",
        status=SourcePermissionStatus.EMPLOYER_PORTAL_AUTOMATION_ALLOWED,
        api_available=False,
        auth_requirements="Respect per-domain robots.txt and terms of service",
        terms_url="https://www.robotstxt.org/orig.html",
        robots_policy="Checked per employer domain before access",
        commercial_reuse_permission="Employer-specific; verify before redistribution",
        collection_permission=True,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=15,
        attribution_requirements="Always link to canonical employer application URL",
        last_permission_review_date=_REVIEW_DATE,
    ),
]

SOURCE_PERMISSION_REGISTRY: dict[str, SourcePermissionRecord] = {r.source_id: r for r in _RECORDS}


def get_source_permission(source_id: str) -> SourcePermissionRecord:
    key = (source_id or "").strip().lower()
    if key in SOURCE_PERMISSION_REGISTRY:
        return SOURCE_PERMISSION_REGISTRY[key]
    return SourcePermissionRecord(
        source_id=key or "unknown",
        display_name=source_id or "Unknown Source",
        region="unknown",
        category="unknown",
        status=SourcePermissionStatus.PERMISSION_UNKNOWN,
        api_available=False,
        auth_requirements="Unknown — manual compliance review required",
        terms_url="",
        robots_policy="Unknown — treat as disallowed until reviewed",
        commercial_reuse_permission="Unknown",
        collection_permission=False,
        browser_automation_permission=False,
        application_submission_permission=False,
        rate_limit_per_min=1,
        attribution_requirements="Unknown",
        last_permission_review_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    )


def list_source_permissions(region: str | None = None) -> list[SourcePermissionRecord]:
    if not region:
        return list(SOURCE_PERMISSION_REGISTRY.values())
    r = region.strip().lower()
    return [rec for rec in SOURCE_PERMISSION_REGISTRY.values() if rec.region == r]


def enforce_collection_permission(source_id: str, has_partner_token: bool = False) -> dict[str, Any]:
    """Fail-closed permission gate for automated job collection."""
    rec = get_source_permission(source_id)
    if rec.status == SourcePermissionStatus.OFFICIAL_API_ALLOWED and rec.collection_permission:
        return {"allowed": True, "status": rec.status.value, "reason": "Official API allowed"}
    if rec.status == SourcePermissionStatus.EMPLOYER_PORTAL_AUTOMATION_ALLOWED and rec.collection_permission:
        return {"allowed": True, "status": rec.status.value, "reason": "Employer career portal permitted (respect robots.txt)"}
    if rec.status == SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY:
        if has_partner_token:
            return {"allowed": True, "status": rec.status.value, "reason": "Authorized partner token supplied"}
        return {"allowed": False, "status": rec.status.value, "reason": "Requires authorized partner credentials"}
    return {
        "allowed": False,
        "status": rec.status.value,
        "reason": f"Automated collection blocked for status={rec.status.value}",
    }


def enforce_submission_permission(source_id: str) -> bool:
    rec = get_source_permission(source_id)
    if rec.status in (
        SourcePermissionStatus.AUTOMATION_PROHIBITED,
        SourcePermissionStatus.HUMAN_ASSISTED_ONLY,
        SourcePermissionStatus.PERMISSION_UNKNOWN,
        SourcePermissionStatus.AUTHORIZED_PARTNER_ONLY,
    ):
        return False
    return bool(rec.application_submission_permission)
