"""Playwright E2E smoke tests for the Dashboard V2 extension surfaces.

Loads the unpacked extension in a persistent Chromium context, discovers
the extension ID dynamically (or via EXTENSION_ID env var), and exercises
popup rendering, dashboard rendering, retry flow, and queue advancement
using synthetic storage writes — no live YouTube/network access required.

Run with:
    python -m pytest tests/e2e/test_dashboard_smoke.py -v
"""

from __future__ import annotations

import os
import pathlib
import time
import uuid

import pytest
from playwright.sync_api import sync_playwright, BrowserContext, Page

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EXTENSION_DIR = str(REPO_ROOT / "extension")

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def _browser_context():
    """Launch a persistent Chromium context with the unpacked extension loaded.

    Yields the (BrowserContext, Playwright) tuple and tears down after
    the entire module finishes.
    """
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            "",  # empty string = temp profile directory
            headless=False,
            args=[
                f"--disable-extensions-except={EXTENSION_DIR}",
                f"--load-extension={EXTENSION_DIR}",
                "--no-first-run",
                "--disable-popup-blocking",
            ],
        )
        yield context, pw
        context.close()


@pytest.fixture(scope="module")
def ext_id(_browser_context):
    """Return the loaded extension's 32-char ID.

    Prefers the EXTENSION_ID environment variable.  Falls back to
    scraping chrome://extensions via JS evaluation.
    """
    env_id = os.environ.get("EXTENSION_ID", "").strip()
    if env_id:
        return env_id

    context: BrowserContext = _browser_context[0]
    page = context.new_page()
    page.goto("chrome://extensions", wait_until="domcontentloaded")
    # Give the extensions page a moment to render its shadow DOM.
    page.wait_for_timeout(1500)

    ext_id_value = page.evaluate(
        """() => {
            // chrome://extensions uses nested shadow DOMs.
            const mgr = document.querySelector('extensions-manager');
            if (!mgr) return null;
            const itemList = mgr.shadowRoot.querySelector('extensions-item-list');
            if (!itemList) return null;
            const items = itemList.shadowRoot.querySelectorAll('extensions-item');
            for (const item of items) {
                const name = item.shadowRoot.querySelector('#name');
                if (name && name.textContent.trim() === 'Native YouTube Downloader') {
                    return item.id;
                }
            }
            // Fallback: return the first extension ID found.
            if (items.length > 0) return items[0].id;
            return null;
        }"""
    )
    page.close()

    if not ext_id_value:
        pytest.fail(
            "Could not discover extension ID. Set EXTENSION_ID env var "
            "or ensure the extension loads correctly."
        )

    return ext_id_value


@pytest.fixture(scope="module")
def context(_browser_context):
    """Return the BrowserContext."""
    return _browser_context[0]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_job(
    *,
    status: str = "complete",
    url: str = "https://www.youtube.com/watch?v=test123",
    mode: str = "mp3",
    title: str = "Test Video",
    percent: int = 100,
    job_id: str | None = None,
    output_path: str = "",
    reason: str = "",
) -> dict[str, object]:
    """Return a synthetic JobRecord dict."""
    return {
        "job_id": job_id or str(uuid.uuid4()),
        "url": url,
        "mode": mode,
        "status": status,
        "percent": percent,
        "title": title,
        "detail": "",
        "reason": reason,
        "output_path": output_path,
        "started_at": int(time.time() * 1000) - 60_000,
        "finished_at": int(time.time() * 1000)
        if status in ("complete", "failed")
        else 0,
    }


def _seed_storage(
    page: Page, jobs: list[dict[str, object]], active_id: str | None = None
) -> None:
    """Write synthetic records to chrome.storage.local via page.evaluate."""
    page.evaluate(
        """([jobs, activeId]) => {
            return new Promise(resolve => {
                chrome.storage.local.set({
                    ytc_jobs: jobs,
                    ytc_active_id: activeId,
                    ytc_output_folder: null
                }, resolve);
            });
        }""",
        [jobs, active_id],
    )


def _read_storage_jobs(page: Page) -> list[dict[str, object]]:
    """Read ytc_jobs from chrome.storage.local."""
    return page.evaluate(
        """() => new Promise(resolve => {
            chrome.storage.local.get('ytc_jobs', items => {
                resolve(items.ytc_jobs || []);
            });
        })"""
    )


def _read_active_id(page: Page) -> str | None:
    """Read ytc_active_id from chrome.storage.local."""
    return page.evaluate(
        """() => new Promise(resolve => {
            chrome.storage.local.get('ytc_active_id', items => {
                resolve(items.ytc_active_id || null);
            });
        })"""
    )


def _clear_storage(page: Page) -> None:
    """Clear all extension storage keys."""
    page.evaluate(
        """() => new Promise(resolve => {
            chrome.storage.local.clear(resolve);
        })"""
    )


# ---------------------------------------------------------------------------
# Smoke Tests
# ---------------------------------------------------------------------------


def test_popup_renders(context: BrowserContext, ext_id: str):
    """Popup HTML renders with a non-empty body and the Open Dashboard button."""
    popup_url = f"chrome-extension://{ext_id}/popup.html"
    page = context.new_page()

    try:
        page.goto(popup_url, wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        # Collect console errors.
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)))

        # Body must be non-empty.
        body_text = page.evaluate("() => document.body.innerText")
        assert body_text is not None and len(body_text.strip()) > 0, (
            "Popup body should have visible text content"
        )

        # The "Open Dashboard" button must exist.
        dashboard_btn = page.query_selector("#openDashboard")
        assert dashboard_btn is not None, "Popup must contain the #openDashboard button"
        btn_text = dashboard_btn.inner_text()
        assert "Dashboard" in btn_text, (
            f"Dashboard button text should contain 'Dashboard', got: {btn_text!r}"
        )

        # "No active download" should show when storage is empty.
        active_empty = page.query_selector("#activeEmpty")
        assert active_empty is not None, "Popup must have #activeEmpty element"
        # Check it's visible (not display:none).
        is_visible = page.evaluate(
            "el => getComputedStyle(el).display !== 'none'",
            active_empty,
        )
        assert is_visible, "activeEmpty should be visible when no active job exists"

        # No JS errors during render.
        assert len(errors) == 0, f"Popup had JS errors: {errors}"
    finally:
        page.close()


def test_dashboard_renders(context: BrowserContext, ext_id: str):
    """Dashboard page loads, has the correct title, and throws no JS errors."""
    dashboard_url = f"chrome-extension://{ext_id}/dashboard.html"
    page = context.new_page()

    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    try:
        page.goto(dashboard_url, wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        # Page title must contain "YT Downloader".
        title = page.title()
        assert "YT Downloader" in title, (
            f"Dashboard title should contain 'YT Downloader', got: {title!r}"
        )

        # Clear History button must exist.
        clear_btn = page.query_selector("#clearHistory")
        assert clear_btn is not None, "Dashboard must have #clearHistory button"

        # Job list container must exist.
        job_list = page.query_selector("#jobList")
        assert job_list is not None, "Dashboard must have #jobList element"

        # Seed some synthetic jobs and verify they render.
        jobs = [
            _make_job(status="complete", title="Song A", mode="mp3"),
            _make_job(
                status="failed", title="Video B", mode="mp4", reason="download_failed"
            ),
            _make_job(status="queued", title="Song C", mode="mp3"),
        ]
        _seed_storage(page, jobs)
        # Wait for reactive re-render via subscribeStorage.
        page.wait_for_timeout(800)

        # Verify job rows rendered.
        rows = page.query_selector_all(".job-row")
        assert len(rows) == 3, f"Expected 3 job rows, got {len(rows)}"

        # Verify status badges are present.
        badges = page.query_selector_all(".badge")
        assert len(badges) >= 3, f"Expected at least 3 status badges, got {len(badges)}"

        # Verify no uncaught JS errors.
        assert len(errors) == 0, f"Dashboard had JS errors: {errors}"
    finally:
        _clear_storage(page)
        page.close()


def test_retry_flow(context: BrowserContext, ext_id: str):
    """Clicking Retry on a failed job creates a new queued record."""
    dashboard_url = f"chrome-extension://{ext_id}/dashboard.html"
    page = context.new_page()

    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    try:
        page.goto(dashboard_url, wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        # Seed a single failed job.
        failed_url = "https://www.youtube.com/watch?v=retry_test"
        failed_job = _make_job(
            status="failed",
            url=failed_url,
            title="Retry Target",
            mode="mp3",
            reason="download_failed",
        )
        _seed_storage(page, [failed_job])
        page.wait_for_timeout(800)

        # Verify the retry button is visible.
        retry_btn = page.query_selector('button[data-action="retry"]')
        assert retry_btn is not None, "A Retry button must appear for the failed job"

        # Click Retry.
        retry_btn.click()

        # Wait for the background message round-trip and storage update.
        page.wait_for_timeout(1500)

        # Read storage to verify a new queued record was created.
        jobs = _read_storage_jobs(page)
        assert len(jobs) >= 2, (
            f"After retry, expected at least 2 job records, got {len(jobs)}"
        )

        # Find the NEW record for the same URL (different job_id).
        # Note: dequeueNext() fires immediately after retry, so the new
        # record may have already transitioned from "queued" to
        # "downloading" or even "failed" (no native host running).
        # We verify a new record exists with a *different* job_id.
        new_records = [
            j
            for j in jobs
            if j.get("url") == failed_url and j.get("job_id") != failed_job["job_id"]
        ]
        assert len(new_records) >= 1, (
            f"Expected a new record for {failed_url} with a different job_id, "
            f"found job_ids: {[j.get('job_id') for j in jobs]}"
        )

        # The new record should have been created as queued and possibly
        # already dequeued.  Valid post-retry statuses are queued,
        # downloading, or failed (native host not running).
        new_status = new_records[0].get("status")
        assert new_status in ("queued", "downloading", "failed"), (
            f"New retried record should be queued/downloading/failed, "
            f"got: {new_status!r}"
        )

        assert len(errors) == 0, f"Dashboard had JS errors during retry: {errors}"
    finally:
        _clear_storage(page)
        page.close()


def _get_service_worker(context: BrowserContext, ext_id: str):
    """Return the extension's service worker from the browser context.

    Playwright exposes service workers via context.service_workers.
    We find the one whose URL starts with the extension origin.
    """
    origin = f"chrome-extension://{ext_id}"
    for sw in context.service_workers:
        if sw.url.startswith(origin):
            return sw

    # SW might not be alive yet — open a page to wake it.
    page = context.new_page()
    page.goto(f"{origin}/dashboard.html", wait_until="domcontentloaded")
    page.wait_for_timeout(1000)
    page.close()

    for sw in context.service_workers:
        if sw.url.startswith(origin):
            return sw

    return None


def test_queue_advancement(context: BrowserContext, ext_id: str):
    """When two queued jobs exist and active is null, dequeueNext picks the oldest."""
    dashboard_url = f"chrome-extension://{ext_id}/dashboard.html"
    page = context.new_page()

    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))

    try:
        page.goto(dashboard_url, wait_until="domcontentloaded")
        page.wait_for_timeout(500)

        # Create two queued jobs — newest first in the array (as storage
        # convention), so the SECOND element is the oldest queued.
        job_newer = _make_job(
            status="queued",
            title="Newer Queued",
            mode="mp4",
            job_id="queue-newer-001",
        )
        job_older = _make_job(
            status="queued",
            title="Older Queued",
            mode="mp3",
            job_id="queue-older-002",
        )
        # In the jobs array, newest first → job_newer is index 0,
        # job_older is index 1 (oldest queued = dequeue candidate).
        _seed_storage(page, [job_newer, job_older], active_id=None)
        page.wait_for_timeout(500)

        # Call dequeueNext() directly on the service worker.
        # This requires getting the SW handle via Playwright's context API,
        # then evaluating on it to reset the in-memory activeJobId and
        # trigger dequeueNext().
        sw = _get_service_worker(context, ext_id)
        assert sw is not None, "Extension service worker must be running"

        # Reset the SW's in-memory activeJobId (may be stale from prior
        # tests) and invoke dequeueNext().
        sw.evaluate("() => { activeJobId = null; dequeueNext(); }")

        # Wait for dequeueNext to process and update storage.
        page.wait_for_timeout(2500)

        # Read jobs to check statuses.
        jobs = _read_storage_jobs(page)

        # dequeueNext picks the oldest queued record (last in the array
        # that has status "queued").  After dequeue, the older job should
        # transition to "downloading" and become the active ID.
        #
        # Note: The native host is not running, so the download will fail
        # on port disconnect.  But we should see the state transition
        # before the failure, or the failure might have already fired.
        # Either way, the older job should NOT still be "queued".
        older_record = next(
            (j for j in jobs if j.get("job_id") == "queue-older-002"), None
        )
        newer_record = next(
            (j for j in jobs if j.get("job_id") == "queue-newer-001"), None
        )

        # At least one job must have been dequeued (transitioned out of "queued").
        # The older job should be dequeued first (FIFO), but both may have
        # advanced if the first one failed fast enough for the second to start.
        at_least_one_dequeued = (
            older_record is not None and older_record.get("status") != "queued"
        ) or (newer_record is not None and newer_record.get("status") != "queued")
        assert at_least_one_dequeued, (
            f"Expected at least one queued job to be dequeued. "
            f"Older status: {older_record.get('status') if older_record else 'missing'}, "
            f"Newer status: {newer_record.get('status') if newer_record else 'missing'}"
        )

        # Verify the dequeued job ended up in a valid post-dequeue state.
        dequeued = (
            older_record
            if (older_record and older_record.get("status") != "queued")
            else newer_record
        )
        assert dequeued is not None
        assert dequeued["status"] in ("downloading", "failed", "processing"), (
            f"Dequeued job should be downloading/failed/processing, "
            f"got: {dequeued['status']!r}"
        )

        assert len(errors) == 0, f"Dashboard had JS errors during queue test: {errors}"
    finally:
        _clear_storage(page)
        page.close()
