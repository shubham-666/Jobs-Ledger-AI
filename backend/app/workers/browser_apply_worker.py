"""
CareerPilot AI — Compliant Playwright Browser Auto-Apply Worker

Why a separate worker?
- Serverless functions (like Vercel) cannot host long-running headless Chromium sessions.
- Run this worker on your Windows 11 PC or any persistent Docker/cloud worker host.

Compliance & Safety (Master Prompt Sections 8, 13, 27):
- Uses isolated ephemeral browser contexts per job (no cross-domain cookie leakage).
- NEVER bypasses CAPTCHA, OTP, MFA, login walls, or anti-bot checks — pauses as NEEDS_USER_ACTION.
- Captures a pre-submission screenshot snapshot before submitting.
- Marks uncertain submission outcomes as NEEDS_RECONCILIATION (never blindly resubmits).

Usage:
    pip install playwright httpx
    playwright install chromium
    python -m app.workers.browser_apply_worker \
        --api https://jobs-ledger-ai-api-shubham666s-projects.vercel.app \
        --resume /path/to/your_resume.pdf \
        --mode dry-run   # use --mode submit only when explicitly approved
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx


FIELD_SELECTORS = {
    "full_name": ['input[name*="name" i]', 'input[id*="name" i]', 'input[autocomplete="name"]'],
    "first_name": ['input[name*="first" i]', 'input[id*="first" i]', 'input[autocomplete="given-name"]'],
    "last_name": ['input[name*="last" i]', 'input[id*="last" i]', 'input[autocomplete="family-name"]'],
    "email": ['input[type="email"]', 'input[name*="email" i]', 'input[id*="email" i]'],
    "phone": ['input[type="tel"]', 'input[name*="phone" i]', 'input[id*="phone" i]'],
    "location": ['input[name*="location" i]', 'input[name*="city" i]', 'input[id*="location" i]'],
    "linkedin_url": ['input[name*="linkedin" i]', 'input[id*="linkedin" i]'],
    "github_url": ['input[name*="github" i]', 'input[id*="github" i]'],
    "portfolio_url": ['input[name*="portfolio" i]', 'input[name*="website" i]', 'input[id*="website" i]'],
    "cover_letter": ['textarea[name*="cover" i]', 'textarea[id*="cover" i]', 'textarea[name*="note" i]'],
}

CAPTCHA_MARKERS = ["recaptcha", "hcaptcha", "cf-turnstile", "verify you are human", "captcha"]


def _try_fill(page: Any, selectors: list[str], value: str) -> bool:
    if not value:
        return False
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                loc.fill(value)
                return True
        except Exception:
            continue
    return False


def _detect_security_challenge(page: Any) -> bool:
    try:
        html_low = (page.content() or "").lower()
        return any(m in html_low for m in CAPTCHA_MARKERS)
    except Exception:
        return False


def run_worker(api_base: str, resume_path: str, mode: str = "dry-run") -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is not installed. Run: pip install playwright && playwright install chromium")
        return 1

    resume_file = Path(resume_path)
    if not resume_file.exists():
        print(f"Resume file not found: {resume_path}")
        return 1

    resp = httpx.post(f"{api_base.rstrip('/')}/api/applications/auto-prepare", timeout=20.0)
    resp.raise_for_status()
    packet = resp.json()
    items = packet.get("items", [])
    print(f"Fetched {len(items)} prepared application packet(s) [mode={mode}, policy={packet.get('permission_mode')}]")

    if not items:
        print("No eligible prepared jobs found. Run Job Discovery first.")
        return 0

    snapshots_dir = Path("./apply_snapshots")
    snapshots_dir.mkdir(exist_ok=True)
    results: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=(mode != "interactive"))
        for idx, item in enumerate(items, 1):
            url = item.get("application_url") or item.get("autofill_preview", {}).get("target_url")
            af = item.get("autofill_preview", {})
            if not url:
                continue

            print(f"\n[{idx}/{len(items)}] Opening {item.get('title')} @ {item.get('company')} -> {url}")
            # Isolated ephemeral browser context (no cross-domain cookies)
            context = browser.new_context()
            page = context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(1500)

                if _detect_security_challenge(page):
                    print("  -> CAPTCHA/Security challenge detected! Pausing as NEEDS_USER_ACTION (never bypassed).")
                    res_item = {"job": item.get("title"), "url": url, "status": "NEEDS_USER_ACTION"}
                    results.append(res_item)
                    _report_result(api_base, item, url, "needs_user_action", [], "CAPTCHA/Security challenge detected")
                    continue

                full_name = af.get("full_name", "")
                parts = full_name.split(" ", 1)
                filled = []
                if _try_fill(page, FIELD_SELECTORS["first_name"], parts[0] if parts else ""):
                    filled.append("first_name")
                if len(parts) > 1 and _try_fill(page, FIELD_SELECTORS["last_name"], parts[1]):
                    filled.append("last_name")
                if _try_fill(page, FIELD_SELECTORS["full_name"], full_name):
                    filled.append("full_name")

                for key in ("email", "phone", "location", "linkedin_url", "github_url", "portfolio_url", "cover_letter"):
                    if _try_fill(page, FIELD_SELECTORS[key], str(af.get(key, ""))):
                        filled.append(key)

                # Attach resume file if file input is present
                try:
                    file_inp = page.locator('input[type="file"]').first
                    if file_inp.count() > 0:
                        file_inp.set_input_files(str(resume_file))
                        filled.append("resume_upload")
                except Exception:
                    pass

                snap_path = snapshots_dir / f"job_{idx}_{item.get('job_id', 'x')[:8]}.png"
                page.screenshot(path=str(snap_path), full_page=True)
                print(f"  -> Filled fields: {filled} | Pre-submission snapshot: {snap_path}")

                if mode == "submit":
                    btn = page.locator('button[type="submit"], input[type="submit"]').first
                    if btn.count() > 0 and btn.is_visible():
                        btn.click()
                        page.wait_for_timeout(2000)
                        body_low = (page.inner_text("body") or "").lower()
                        if any(k in body_low for k in ("thank you", "application received", "submitted", "we received")):
                            status = "SUBMITTED"
                        else:
                            status = "NEEDS_RECONCILIATION"
                        print(f"  -> Post-submit status: {status}")
                        results.append({"job": item.get("title"), "url": url, "status": status, "filled": filled, "snapshot": str(snap_path)})
                        _report_result(api_base, item, url, status.lower(), filled, f"Snapshot: {snap_path}")
                    else:
                        results.append({"job": item.get("title"), "url": url, "status": "NEEDS_USER_ACTION", "filled": filled, "snapshot": str(snap_path)})
                        _report_result(api_base, item, url, "needs_user_action", filled, "Submit button not found / requires manual step")
                else:
                    results.append({"job": item.get("title"), "url": url, "status": "PREPARED_DRY_RUN", "filled": filled, "snapshot": str(snap_path)})
            except Exception as exc:
                print(f"  -> Error: {exc}")
                results.append({"job": item.get("title"), "url": url, "status": "FAILED", "error": str(exc)})
                _report_result(api_base, item, url, "failed", [], str(exc))
            finally:
                context.close()
        browser.close()

    report_path = snapshots_dir / "run_report.json"
    report_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nDone. Report saved to {report_path}")
    return 0


def _report_result(api_base: str, item: dict[str, Any], url: str, status: str, filled: list[str], note: str) -> None:
    try:
        httpx.post(
            f"{api_base.rstrip('/')}/api/applications/report-result",
            json={
                "job_id": item.get("job_id"),
                "title": item.get("title", "Role"),
                "company": item.get("company", "Company"),
                "application_url": url,
                "status": status,
                "filled_fields": filled,
                "note": note,
            },
            timeout=10.0,
        )
    except Exception as exc:
        print(f"  -> Warning: could not report result to API: {exc}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CareerPilot AI Playwright Auto-Apply Worker")
    parser.add_argument("--api", default="https://jobs-ledger-ai-api-shubham666s-projects.vercel.app")
    parser.add_argument("--resume", required=True, help="Path to your PDF/DOCX resume file")
    parser.add_argument("--mode", choices=["dry-run", "interactive", "submit"], default="dry-run")
    args = parser.parse_args()
    sys.exit(run_worker(args.api, args.resume, args.mode))
