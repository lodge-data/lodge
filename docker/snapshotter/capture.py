"""Workspace screenshot worker.

SAFETY DEPENDENCY: this browser holds the service user's session
cookies while rendering member-authored app code. That is safe only
because the standalone app preview iframe is sandboxed WITHOUT
allow-same-origin (an opaque origin cannot read cookies). If that
sandbox attribute ever changes, this worker must move to a
least-privilege account first.

Loops forever: log in as the snapshot service user, ask the API which
workspaces have been edited since their last capture, open each one's
page in headless Chromium under the workspace's own branch, screenshot it
(only its ``data-snapshot-target`` region for a ``region`` capture: an app's
run page marks the app), and post the image back.

Deliberately stateless: the API owns what is pending and what was
captured; this process owns only a browser. Crash-safe by construction,
one workspace at a time, screenshots the page exactly as a member would
see it.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any

import requests
from capture_limits import run_capture
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

WEB_URL = os.environ["LODGE_SNAPSHOT_WEB_URL"].rstrip("/")
API_URL = os.environ.get("LODGE_SNAPSHOT_API_URL", WEB_URL).rstrip("/")
EMAIL = os.environ["LODGE_SNAPSHOT_EMAIL"]
PASSWORD = os.environ["LODGE_SNAPSHOT_PASSWORD"]
INTERVAL_SECONDS = int(os.environ.get("LODGE_SNAPSHOT_INTERVAL_SECONDS", "300"))
SETTLE_SECONDS = float(os.environ.get("LODGE_SNAPSHOT_SETTLE_SECONDS", "12"))
VIEWPORT = {"width": 1440, "height": 900}
JPEG_QUALITY = 70
# A ``region`` capture is photographed as the part of the page marked
# ``data-snapshot-target`` alone (an app's run page marks the app, so the bar
# above it is not in the thumbnail), once ``data-snapshot-ready`` appears in it.
TARGET = "[data-snapshot-target]"
READY = f"{TARGET} [data-snapshot-ready]"
TARGET_TIMEOUT_MS = 15_000
READY_TIMEOUT_MS = 30_000

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
)
log = logging.getLogger("snapshotter")


def login() -> requests.Session:
    session = requests.Session()
    response = session.post(
        f"{API_URL}/api/auth/login",
        json={"email": EMAIL, "password": PASSWORD},
        timeout=30,
    )
    response.raise_for_status()
    return session


def pending(session: requests.Session) -> list[dict[str, Any]]:
    response = session.get(
        f"{API_URL}/api/workspace-thumbnails/pending", params={"limit": 20}, timeout=30
    )
    response.raise_for_status()
    return response.json()


def wait_for_region(page: Any) -> Any:
    """The page's capture region, once what it shows is ready.

    A page without the region is not the page this capture expects (an older
    frontend still serving it): fail rather than store its chrome. A region
    that never reports ready (an app whose build failed) is still captured as
    it stands: the feed is stalest-first, so retrying it forever would block
    every capture behind it.
    """

    region = page.locator(TARGET).first
    try:
        region.wait_for(state="visible", timeout=TARGET_TIMEOUT_MS)
    except PlaywrightTimeout as exc:
        raise RuntimeError(f"capture page has no visible {TARGET} region") from exc
    try:
        page.wait_for_selector(READY, state="attached", timeout=READY_TIMEOUT_MS)
    except PlaywrightTimeout:
        log.warning("capture region not ready within %d ms", READY_TIMEOUT_MS)
    return region


def capture_one(browser: Any, session: requests.Session, item: dict[str, Any]) -> None:
    # ``observer=1`` puts the page session in read-only mode: a capture
    # must never bump the workspace it is photographing.
    path = item["capture_path"]
    joiner = "&" if "?" in path else "?"
    target = f"{WEB_URL}{path}{joiner}observer=1"
    context = browser.new_context(viewport=VIEWPORT)
    try:
        # The product authenticates by cookie; hand the service session's
        # cookies to the browser so the page loads as the service user.
        context.add_cookies(
            [
                {
                    "name": c.name,
                    "value": c.value,
                    "url": API_URL,
                }
                for c in session.cookies
            ]
        )
        branch_id = item.get("project_branch_id")
        if branch_id:
            # The frontend reads its selected branch from localStorage;
            # seeding it before load renders the workspace on the branch
            # that actually owns it instead of main.
            context.add_init_script(
                "localStorage.setItem("
                f"{json.dumps('lodge.projectBranch.' + str(item['project_id']))},"
                f" {json.dumps(str(branch_id))})"
            )
        page = context.new_page()
        page.goto(target, wait_until="load", timeout=60_000)
        region = wait_for_region(page) if item["region"] else None
        if region is None:
            try:
                page.wait_for_load_state("networkidle", timeout=30_000)
            except PlaywrightTimeout:
                # Live surfaces (maps, realtime) never go network-idle;
                # the settle delay below is the real wait for them.
                pass
        # Also the wait for a ready app's own data: it mounts, then loads.
        page.wait_for_timeout(SETTLE_SECONDS * 1_000)
        if region is None:
            image = page.screenshot(type="jpeg", quality=JPEG_QUALITY)
            width, height = VIEWPORT["width"], VIEWPORT["height"]
        else:
            box = region.bounding_box()
            if box is None:
                raise RuntimeError(f"capture page's {TARGET} region is not visible")
            image = page.screenshot(type="jpeg", quality=JPEG_QUALITY, clip=box)
            width, height = round(box["width"]), round(box["height"])
    finally:
        context.close()

    upload = session.post(
        f"{API_URL}/api/workspace-thumbnails/{item['workspace_kind']}/{item['workspace_id']}",
        params={
            "source_updated_at": item["source_updated_at"],
            "width": width,
            "height": height,
        },
        data=image,
        headers={"Content-Type": "image/jpeg"},
        timeout=60,
    )
    upload.raise_for_status()
    log.info(
        "captured %s/%s (%d KB)",
        item["workspace_kind"],
        item["workspace_id"],
        len(image) // 1024,
    )


def capture_isolated(item: dict[str, Any]) -> None:
    run_capture([sys.executable, __file__, "--capture-one"], json.dumps(item))


def main() -> None:
    while True:
        try:
            with login() as session:
                items = pending(session)
            if items:
                log.info("pending captures: %d", len(items))
            for item in items:
                try:
                    capture_isolated(item)
                except Exception:
                    log.exception(
                        "capture failed for %s/%s",
                        item.get("workspace_kind"),
                        item.get("workspace_id"),
                    )
                    # A struggling browser must not immediately be followed by
                    # more captures on the same production host.
                    break
        except Exception:
            log.exception("snapshot cycle failed")
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    if sys.argv[1:] == ["--capture-one"]:
        item = json.load(sys.stdin)
        with login() as session, sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                channel="chrome", args=["--disable-dev-shm-usage", "--no-sandbox"]
            )
            try:
                capture_one(browser, session, item)
            finally:
                browser.close()
    else:
        main()
