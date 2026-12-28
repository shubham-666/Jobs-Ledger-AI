"""Comprehensive unit & integration tests for Global Job Discovery & Company Career Site Intelligence.

Tests all 15 ATS adapters, global/India/professional connectors, permission enforcement,
deduplication, expired listings, missing publication dates, invalid URLs, company discovery
and vacancy diffing, Section 7 100-point matching with hard eligibility override, worker
runtime (locking, rate limits, backoff, DLQ, crash recovery), and Section 9 coverage report.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.global_discovery.ats_adapters import ATS_ADAPTERS, detect_ats_and_board
from app.global_discovery.company_discovery import CompanyDiscoveryWorker
from app.global_discovery.global_connectors import CONNECTOR_REGISTRY
from app.global_discovery.permission_registry import (
    SOURCE_PERMISSION_REGISTRY,
    SourcePermissionStatus,
    enforce_collection_permission,
    enforce_submission_permission,
    get_source_permission,
)
from app.global_discovery.pipeline import (
    CandidateMatchProfile,
    DiscoveryWorkerRuntime,
    build_source_coverage_report,
    deduplicate_jobs,
    score_job_match_100,
    sort_latest_first,
)
from app.global_discovery.schema import build_normalized_job, parse_iso_date_strict
from app.main import app


def test_permission_registry_covers_all_required_sources():
    required_india = {
        "naukri", "foundit", "instahyre", "hirist", "cutshort", "iimjobs",
        "internshala", "freshersworld", "timesjobs", "shine", "apna", "ncs",
    }
    required_global = {
        "adzuna", "jooble", "careerjet", "reed", "usajobs", "arbeitnow", "remotive",
        "wellfound", "yc_workatastartup", "dice", "eures", "seek", "jora",
        "jobstreet", "bayt", "gulftalent",
    }
    required_prof = {"linkedin", "indeed"}
    required_ats = {
        "greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee",
        "personio", "teamtailor", "breezyhr", "rippling", "workday", "icims",
        "successfactors", "taleo", "cornerstone",
    }
    all_keys = set(SOURCE_PERMISSION_REGISTRY.keys())
    assert required_india.issubset(all_keys)
    assert required_global.issubset(all_keys)
    assert required_prof.issubset(all_keys)
    assert required_ats.issubset(all_keys)
    assert "direct_employer" in all_keys

    # Unknown source fails closed
    unk = get_source_permission("mystery-scraper-site")
    assert unk.status == SourcePermissionStatus.PERMISSION_UNKNOWN
    assert enforce_collection_permission("mystery-scraper-site")["allowed"] is False
    assert enforce_submission_permission("mystery-scraper-site") is False


def test_permission_enforcement_blocks_restricted_platforms():
    assert enforce_collection_permission("linkedin")["allowed"] is False
    assert enforce_collection_permission("indeed")["allowed"] is False
    assert enforce_collection_permission("naukri")["allowed"] is False
    assert enforce_submission_permission("linkedin") is False
    assert enforce_submission_permission("naukri") is False
    # Partner-only allowed ONLY when authorized token exists
    assert enforce_collection_permission("linkedin", has_partner_token=True)["allowed"] is True
    # Official public APIs allowed
    assert enforce_collection_permission("remotive")["allowed"] is True
    assert enforce_collection_permission("greenhouse")["allowed"] is True


def test_all_15_ats_adapters_detect_and_parse():
    assert len(ATS_ADAPTERS) == 15
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    sample_cases = [
        ("greenhouse", "https://boards.greenhouse.io/stripe/jobs/1", "stripe", {"jobs": [{"id": 1, "title": "Python Engineer", "absolute_url": "https://boards.greenhouse.io/stripe/jobs/1", "location": {"name": "Remote"}, "content": "Python FastAPI", "updated_at": today}]}),
        ("lever", "https://jobs.lever.co/vercel/abc", "vercel", [{"id": "abc", "text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/vercel/abc", "categories": {"location": "Bengaluru"}, "workplaceType": "remote", "descriptionPlain": "Python", "createdAt": today}]),
        ("ashby", "https://jobs.ashbyhq.com/linear/123", "linear", {"jobs": [{"id": "123", "title": "AI Engineer", "jobUrl": "https://jobs.ashbyhq.com/linear/123", "location": "Remote", "isRemote": True, "descriptionPlain": "LLM RAG", "publishedAt": today}]}),
        ("smartrecruiters", "https://jobs.smartrecruiters.com/Bosch/42", "Bosch", {"content": [{"id": "42", "name": "Java Dev", "company": {"name": "Bosch"}, "location": {"city": "Bengaluru", "country": "IN"}, "releasedDate": today}]}),
        ("workable", "https://apply.workable.com/acme/j/XYZ/", "acme", {"jobs": [{"shortcode": "XYZ", "title": "SRE", "url": "https://apply.workable.com/acme/j/XYZ/", "city": "Berlin", "country": "Germany", "published_on": today}]}),
        ("recruitee", "https://acme.recruitee.com/o/eng", "acme", {"offers": [{"id": 7, "title": "Full Stack", "company_name": "Acme", "careers_apply_url": "https://acme.recruitee.com/o/eng", "location": "Amsterdam", "published_at": today}]}),
        ("personio", "https://acme.jobs.personio.de/job/9", "acme", f"<workzag-jobs><position><id>9</id><name>Data Engineer</name><office>Munich</office><createdAt>{today}</createdAt><jobDescriptions><jobDescription><value>Python SQL</value></jobDescription></jobDescriptions></position></workzag-jobs>"),
        ("teamtailor", "https://acme.teamtailor.com/jobs/5", "acme", f"<rss><channel><item><guid>5</guid><title>ML Engineer</title><link>https://acme.teamtailor.com/jobs/5</link><description>PyTorch</description><pubDate>{today}</pubDate></item></channel></rss>"),
        ("breezyhr", "https://acme.breezy.hr/p/123", "acme", [{"id": "123", "name": "DevOps", "url": "https://acme.breezy.hr/p/123", "location": {"name": "London", "is_remote": True}, "published_date": today}]),
        ("rippling", "https://ats.rippling.com/acme/jobs/88", "acme", {"items": [{"uuid": "88", "name": "Platform Eng", "url": "https://ats.rippling.com/acme/jobs/88", "location": "US", "createdOn": today}]}),
        ("workday", "https://acme.myworkdayjobs.com/en-US/Careers/job/1", "acme", {"jobPostings": [{"title": "Staff Eng", "externalPath": "/job/1", "locationsText": "India", "postedOn": today}]}),
        ("icims", "https://careers-acme.icims.com/jobs/1", "careers-acme", {"jobs": [{"id": "1", "title": "QA Eng", "url": "https://careers-acme.icims.com/jobs/1", "location": "Pune", "posted_date": today}]}),
        ("successfactors", "https://acme.successfactors.eu/career", "acme", {"jobs": [{"jobReqId": "SF1", "title": "Cloud Arch", "url": "https://acme.successfactors.eu/job/SF1", "location": "Germany", "postedDate": today}]}),
        ("taleo", "https://acme.taleo.net/careersection/ex", "acme", {"jobs": [{"contestNumber": "T1", "title": "Java Lead", "url": "https://acme.taleo.net/job/T1", "location": "Hyderabad", "postedDate": today}]}),
        ("cornerstone", "https://acme.csod.com/ats/careersite", "acme", {"jobs": [{"id": "C1", "title": "Product Eng", "url": "https://acme.csod.com/job/C1", "location": "Singapore", "postedDate": today}]}),
    ]

    for provider_id, url, expected_board, payload in sample_cases:
        det = detect_ats_and_board(url)
        assert det["detected"] is True, f"Failed to detect {provider_id}"
        assert det["ats_provider"] == provider_id
        assert det["board_id"] == expected_board
        parsed = ATS_ADAPTERS[provider_id].parse_payload(payload, expected_board, "Acme")
        assert len(parsed) == 1
        assert parsed[0].ats_provider == provider_id
        assert parsed[0].is_direct_employer is True


def test_global_connectors_auth_handoff_and_parsers():
    # Key-based connectors report auth_required without env keys
    for sid in ("adzuna", "jooble", "careerjet", "reed", "usajobs"):
        st = CONNECTOR_REGISTRY[sid].status()
        assert st["connector_state"] in ("auth_required", "working")
    # Handoff connectors generate valid URLs and block automated fetch
    li_url = CONNECTOR_REGISTRY["linkedin"].build_handoff_url("Python Backend", "India")
    assert "linkedin.com/jobs/search" in li_url
    nk_url = CONNECTOR_REGISTRY["naukri"].build_handoff_url("Python Backend", "India")
    assert "naukri.com" in nk_url
    with pytest.raises(PermissionError):
        CONNECTOR_REGISTRY["naukri"].fetch("Python", "India")

    # Public API parsers work cleanly on sample payloads
    rem = CONNECTOR_REGISTRY["remotive"].parse_response({"jobs": [{"id": 10, "title": "Python Dev", "company_name": "Foo", "url": "https://remotive.com/jobs/10", "publication_date": "2026-12-28", "salary": "$90k - $120k"}]})
    assert len(rem) == 1 and rem[0].salary_currency == "USD" and rem[0].salary_min == 90000.0
    arb = CONNECTOR_REGISTRY["arbeitnow"].parse_response({"data": [{"slug": "s1", "title": "Go Dev", "company_name": "Bar", "url": "https://www.arbeitnow.com/jobs/s1", "location": "Berlin", "remote": True, "created_at": 1735344000}]})
    assert len(arb) == 1 and arb[0].country == "DE" and arb[0].remote_mode == "remote"


def test_missing_dates_invalid_urls_expired_and_dedup():
    assert parse_iso_date_strict("") is None
    assert parse_iso_date_strict("recent") is None
    assert parse_iso_date_strict("not-a-date") is None

    bad = build_normalized_job(source_id="remotive", source_job_id="b1", title="Eng", company="Unknown", application_url="javascript:alert(1)", description="Pay registration fee to apply")
    assert bad.status in ("suspicious", "scam")
    assert "invalid_application_url" in bad.authenticity_flags
    assert bad.published_at is None
    assert bad.freshness_bucket == "unknown"

    expired = build_normalized_job(source_id="remotive", source_job_id="e1", title="Old", company="Corp", application_url="https://corp.com/jobs/1", expired=True)
    assert expired.status == "expired"

    # Dedup prefers direct employer page over aggregator
    agg = build_normalized_job(source_id="remotive", source_job_id="1", title="Senior Python Engineer", company="Stripe", application_url="https://remotive.com/jobs/1", is_direct_employer=False)
    direct = build_normalized_job(source_id="greenhouse", source_job_id="2", title="Senior Python Engineer", company="Stripe", application_url="https://boards.greenhouse.io/stripe/jobs/2", ats_provider="greenhouse", is_direct_employer=True)
    deduped = deduplicate_jobs([agg, direct])
    assert len(deduped) == 1
    assert deduped[0].is_direct_employer is True
    assert deduped[0].source_id == "greenhouse"


def test_latest_job_prioritization():
    now = datetime.now(timezone.utc)
    j_old = build_normalized_job(source_id="remotive", source_job_id="o", title="Old", company="A", application_url="https://a.com/1", raw_published_at=(now - timedelta(days=15)).strftime("%Y-%m-%d"))
    j_unk = build_normalized_job(source_id="remotive", source_job_id="u", title="Unk", company="B", application_url="https://b.com/1", raw_published_at=None)
    j_3d = build_normalized_job(source_id="remotive", source_job_id="3", title="3d", company="C", application_url="https://c.com/1", raw_published_at=(now - timedelta(days=2)).strftime("%Y-%m-%d"))
    j_24h = build_normalized_job(source_id="remotive", source_job_id="1", title="24h", company="D", application_url="https://d.com/1", raw_published_at=now.strftime("%Y-%m-%d"))

    ranked = sort_latest_first([j_old, j_unk, j_3d, j_24h])
    assert [j.source_job_id for j in ranked] == ["1", "3", "o", "u"]


def test_company_discovery_and_vacancy_diff():
    worker = CompanyDiscoveryWorker()
    html = '<a href="/careers">Careers</a><a href="https://boards.greenhouse.io/acme">Open Roles</a>'
    links = worker.extract_career_links_from_html("https://acme.com", html)
    assert any("boards.greenhouse.io/acme" in l for l in links)

    rec = worker.register_company("Acme Inc", "https://acme.com", candidate_career_links=links)
    assert rec.ats_provider == "greenhouse"
    assert rec.board_id == "acme"
    assert rec.collection_allowed is True

    j1 = build_normalized_job(source_id="greenhouse", source_job_id="1", title="Backend", company="Acme Inc", application_url="https://boards.greenhouse.io/acme/jobs/1", is_direct_employer=True)
    j2 = build_normalized_job(source_id="greenhouse", source_job_id="2", title="AI Eng", company="Acme Inc", application_url="https://boards.greenhouse.io/acme/jobs/2", is_direct_employer=True)
    d1 = worker.diff_vacancies("acme.com", [j1, j2])
    assert set(d1["opened"]) == {"1", "2"} and d1["closed"] == []

    j1_mod = build_normalized_job(source_id="greenhouse", source_job_id="1", title="Senior Backend", company="Acme Inc", application_url="https://boards.greenhouse.io/acme/jobs/1", is_direct_employer=True)
    d2 = worker.diff_vacancies("acme.com", [j1_mod])
    assert d2["modified"] == ["1"] and d2["closed"] == ["2"]

    perms = worker.recheck_permissions()
    assert perms["acme.com"] == "OFFICIAL_API_ALLOWED"


def test_section_7_matching_100_points_and_mandatory_override():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    job_good = build_normalized_job(
        source_id="greenhouse", source_job_id="g1", title="Python FastAPI Backend Engineer",
        company="GoodCorp", application_url="https://boards.greenhouse.io/good/jobs/1",
        location="Bengaluru, India (Remote)", description="3+ years experience with Python, FastAPI, PostgreSQL, Docker.",
        raw_published_at=today, remote_flag=True, is_direct_employer=True,
    )
    cand = CandidateMatchProfile(
        skills=["python", "fastapi", "postgresql", "docker"],
        years_experience=5.0,
        preferred_countries=["IN"],
        work_authorized_countries=["IN"],
        resume_keywords=["python", "fastapi", "backend"],
    )
    res = score_job_match_100(job_good, cand)
    assert res["eligible"] is True
    assert res["total_score"] >= 85.0
    assert res["recommendation"] == "apply"

    # Mandatory failure (no sponsorship outside authorized country) overrides high score
    job_no_sp = build_normalized_job(
        source_id="greenhouse", source_job_id="n1", title="Python FastAPI Engineer",
        company="USCorp", application_url="https://boards.greenhouse.io/uscorp/jobs/1",
        location="San Francisco, US", description="Python, FastAPI, PostgreSQL, Docker. No visa sponsorship available.",
        raw_published_at=today, remote_flag=False, is_direct_employer=True,
    )
    res_block = score_job_match_100(job_no_sp, cand)
    assert res_block["eligible"] is False
    assert res_block["recommendation"] == "ineligible"
    assert any("sponsorship" in f.lower() for f in res_block["mandatory_failures"])


def test_worker_runtime_lock_retry_dlq_pause_recovery_and_coverage():
    rt = DiscoveryWorkerRuntime(max_retries=2)
    assert rt.acquire_lock("remotive") is True
    assert rt.acquire_lock("remotive") is False
    rt.release_lock("remotive")

    # Rate limit enforced
    assert rt.check_rate_limit("remotive", 2) is True
    assert rt.check_rate_limit("remotive", 2) is False

    # Backoff + DLQ after retries exhausted
    fail_res = rt.execute_with_retry("arbeitnow", "k-fail", lambda: (_ for _ in ()).throw(RuntimeError("boom")), base_backoff=0.0)
    assert fail_res["status"] == "dead_lettered"
    assert len(rt.dead_letters) == 1

    # Pause blocks execution
    rt.pause()
    assert rt.execute_with_retry("remotive", "k-pause", lambda: [])["status"] == "paused"
    rt.resume()

    # Success + idempotency
    sample = build_normalized_job(source_id="remotive", source_job_id="s1", title="Python Dev", company="OkCo", application_url="https://ok.co/1", raw_published_at=datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    ok = rt.execute_with_retry("remotive", "k-ok", lambda: [sample], base_backoff=0.0)
    assert ok["status"] == "ok"
    assert rt.execute_with_retry("remotive", "k-ok", lambda: [sample])["status"] == "skipped_duplicate"

    # Crash recovery snapshot/restore
    snap = rt.snapshot_state()
    rt2 = DiscoveryWorkerRuntime()
    rt2.restore_state(snap)
    assert rt2.request_count == rt.request_count
    assert rt2.last_sync_at == rt.last_sync_at

    # Coverage report
    report = build_source_coverage_report({"remotive": [sample]}, rt)
    assert report["integrated_sources_count"] == len(CONNECTOR_REGISTRY)
    assert "remotive" in report["working_sources"]
    assert "arbeitnow" in report["failed_sources"]
    assert report["unique_jobs_after_deduplication"] == 1
    assert report["freshness_distribution"]["24h"] == 1


def test_api_v2_discovery_endpoints():
    client = TestClient(app)
    r_perm = client.get("/api/v2/discovery/permissions")
    assert r_perm.status_code == 200
    assert len(r_perm.json()) >= 45

    r_conn = client.get("/api/v2/discovery/connectors")
    assert r_conn.status_code == 200
    assert len(r_conn.json()["ats_adapters"]) == 15

    r_det = client.post("/api/v2/discovery/ats/detect", json={"url": "https://jobs.ashbyhq.com/openai/abc"})
    assert r_det.status_code == 200
    assert r_det.json()["ats_provider"] == "ashby"

    r_reg = client.post(
        "/api/v2/discovery/companies/register",
        json={"company_name": "Stripe", "website_or_career_url": "https://stripe.com", "candidate_career_links": ["https://boards.greenhouse.io/stripe"]},
    )
    assert r_reg.status_code == 200
    assert r_reg.json()["ats_provider"] == "greenhouse"

    r_cov = client.get("/api/v2/discovery/coverage-report")
    assert r_cov.status_code == 200
    assert "freshness_distribution" in r_cov.json()
