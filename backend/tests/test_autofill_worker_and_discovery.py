from __future__ import annotations

from app.models.v2_entities import CandidateFact, CountryRiskSnapshot, JobSourceRegistry
from app.services import live_job_discovery, resume_autofill


def test_resume_autofill_extracts_and_records_unverified_facts(db_session):
    sample = (
        "Shubham Tiwari\n"
        "shubham.test@example.com | +91-9876543210\n"
        "https://www.linkedin.com/in/shubham-tiwari\n"
        "https://github.com/shubham-666\n"
        "Skills: Python, FastAPI, Java, Spring Boot, PostgreSQL, React, Docker, AI\n"
    )
    extracted = resume_autofill.extract_profile_from_resume_text(sample)
    assert extracted["full_name"] == "Shubham Tiwari"
    assert extracted["email"] == "shubham.test@example.com"
    assert "+91-9876543210" in extracted["phone"]
    assert "linkedin.com/in/shubham-tiwari" in extracted["linkedin_url"]
    assert "github.com/shubham-666" in extracted["github_url"]
    assert "python" in extracted["skills"] and "fastapi" in extracted["skills"]

    updated = resume_autofill.apply_extracted_fields_to_profile(db_session, extracted)
    assert updated["full_name"] == "Shubham Tiwari"

    facts = db_session.query(CandidateFact).filter(CandidateFact.source == "resume_parse").all()
    assert len(facts) >= 4
    # Master Prompt Section 3: extracted resume facts start unverified until confirmed
    assert all(f.verification_status == "user_unverified" for f in facts)


def test_profile_and_auto_prepare_and_worker_report_endpoints(client, db_session):
    r_get = client.get("/api/profile")
    assert r_get.status_code == 200
    assert "full_name" in r_get.json()

    r_put = client.put("/api/profile", json={"full_name": "Test User", "email": "test@example.com", "location": "Bengaluru, India", "skills": ["python", "ai"]})
    assert r_put.status_code == 200
    assert r_put.json()["full_name"] == "Test User"
    assert r_put.json()["location"] == "Bengaluru, India"

    prep = client.post("/api/applications/auto-prepare", json={
        "job_items": [{"title": "AI Engineer", "company": "Acme AI", "application_url": "https://boards.greenhouse.io/acme/1", "snippet": "Python AI"}]
    })
    assert prep.status_code == 200
    body = prep.json()
    assert body["prepared_count"] >= 1
    assert body["items"][0]["autofill_preview"]["full_name"] == "Test User"

    rep_ok = client.post("/api/applications/report-result", json={
        "title": "AI Engineer", "company": "Acme AI", "application_url": "https://boards.greenhouse.io/acme/1",
        "status": "needs_user_action", "filled_fields": ["full_name", "email"], "note": "CAPTCHA detected"
    })
    assert rep_ok.status_code == 200
    assert rep_ok.json()["status"] == "needs_user_action"

    rep_bad = client.post("/api/applications/report-result", json={"status": "bogus_status"})
    assert rep_bad.status_code == 400


def test_strip_html_double_unescape_and_seed_defaults(db_session):
    raw = "&lt;div class=&quot;intro&quot;&gt;&lt;p&gt;Product &amp; Platform&lt;/p&gt;&lt;/div&gt;"
    clean = live_job_discovery._strip_html(raw)
    assert "<div" not in clean and "&amp;" not in clean
    assert "Product & Platform" in clean

    links = live_job_discovery.build_multi_site_search_links(["Python Backend"], ["India", "Remote"])
    naukri_remote = [l for l in links if l["source"] == "Naukri" and l["location"] == "Remote"]
    assert naukri_remote and naukri_remote[0]["badge"] == "Jobs"

    assert db_session.query(JobSourceRegistry).count() >= 5
    assert db_session.query(CountryRiskSnapshot).count() >= 4
