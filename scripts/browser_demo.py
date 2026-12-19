"""Run the real browser walkthrough and capture overview and recovery screenshots."""
import argparse
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--chrome", help="Use an installed Chrome executable")
    parser.add_argument("--output", type=Path, default=Path("docs/screenshots"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=args.chrome)
        page = browser.new_page(viewport={"width": 1440, "height": 1040}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        health = page.request.get(f"{args.url.rstrip('/')}/api/health", timeout=15_000)
        assert health.ok, f"Frontend API proxy returned HTTP {health.status}"
        page.goto(args.url, wait_until="domcontentloaded")
        expect(page.get_by_role("heading", name="Resilience overview")).to_be_visible()
        expect(page.get_by_text(re.compile(r"9,\d{3} baseline records"))).to_be_visible(timeout=60000)
        expect(page.get_by_text("Live", exact=True)).to_be_visible(timeout=15000)
        baseline = page.get_by_label("Active baseline")
        expect(baseline.locator("option[value='']")).to_have_text(re.compile(r"^Auto · small · seed 42$"))
        baseline.select_option("generate")
        expect(page).to_have_url(re.compile(r"/lab#baselines$"))
        expect(page.locator("#baselines").get_by_label("Dataset size")).to_be_visible()
        page.go_back()
        expect(page.get_by_role("heading", name="Resilience overview")).to_be_visible()
        page.screenshot(path=args.output / "overview.png", full_page=True)
        page.get_by_role("button", name="Guided demo", exact=True).first.click()
        expect(page).to_have_url(re.compile(r"/demo$"))
        expect(page.get_by_role("heading", level=1)).to_have_text("Guided demonstration")
        expect(page.get_by_role("heading", name="Resilience overview")).to_have_count(0)
        page.get_by_role("button", name="Inject duplicate transactions").click()
        preview = page.get_by_role("button", name="Preview recovery", exact=True)
        expect(preview).to_be_visible(timeout=60000)
        expect(page.get_by_text("Experimentally verified", exact=False).first).to_be_visible()
        preview.click()
        expect(page.get_by_role("heading", name="Before and after")).to_be_visible()
        expect(page.get_by_role("button", name="Apply recovery")).to_be_disabled()
        page.get_by_label("I approve this sandbox recovery").check()
        page.get_by_role("button", name="Apply recovery").click()
        expect(page.get_by_text("Integrity verified", exact=True).last).to_be_visible(timeout=60000)
        page.screenshot(path=args.output / "recovery.png", full_page=True)
        page.get_by_role("button", name="View incident report").click()
        expect(page.get_by_role("heading", name="Incident Command Center")).to_be_visible()
        page.get_by_role("link", name="Data Lineage", exact=True).click()
        expect(page.get_by_role("button", name="Payment processing")).to_be_visible()
        page.get_by_role("button", name="Payment processing").click()
        expect(page.get_by_role("cell", name="Financial reporting")).to_be_visible()
        page.get_by_role("link", name="SQL Explorer", exact=True).click()
        expect(page).to_have_url(re.compile(r"/sql$"))
        expect(page.get_by_role("heading", level=1)).to_have_text("SQL Engineering Explorer")
        page.get_by_role("button", name="Run and explain").click()
        expect(page.get_by_role("heading", name="Execution plan")).to_be_visible()
        page.get_by_role("link", name="ML Evaluation", exact=True).click()
        page.get_by_role("button", name="Train and evaluate").click()
        expect(page.get_by_role("heading", name="Measured detector performance")).to_be_visible(timeout=90000)
        page.get_by_role("link", name="System Monitoring", exact=True).click()
        expect(page.get_by_role("heading", name="Runtime and event transport")).to_be_visible()
        page.go_back()
        expect(page).to_have_url(re.compile(r"/ml$"))
        expect(page.get_by_role("heading", level=1)).to_have_text("ML Evaluation")
        page.go_forward()
        expect(page).to_have_url(re.compile(r"/monitoring$"))
        expect(page.get_by_role("heading", level=1)).to_have_text("System Monitoring")
        page.reload()
        expect(page.get_by_role("heading", level=1)).to_have_text("System Monitoring")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
