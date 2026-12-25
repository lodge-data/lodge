"""Run the capture worker against a local HTTP fixture in its built image."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import requests
from playwright.sync_api import sync_playwright

proofs: list[dict[str, list[str]]] = []
uploads: list[bytes] = []
app_uploads: list[dict[str, object]] = []
app_mounted = False
reject_upload = False


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        pass

    def reply(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/api/workspace-thumbnails/pending":
            assert self.headers.get("Cookie") == "session=fixture"
            self.reply(200, json.dumps([ITEM]).encode())
        elif url.path == "/render-proof":
            proofs.append(parse_qs(url.query))
            self.reply(200, b"{}")
        elif url.path == "/app-mounted":
            global app_mounted
            app_mounted = True
            self.reply(200, b"{}")
        elif url.path == "/app-run":
            assert parse_qs(url.query)["observer"] == ["1"]
            self.reply(200, APP_PAGE.encode(), "text/html")
        elif url.path == "/workspace":
            assert parse_qs(url.query)["observer"] == ["1"]
            self.reply(200, PAGE.encode(), "text/html")
        else:
            self.reply(404, b"{}")

    def do_POST(self) -> None:
        data = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/auth/login":
            assert json.loads(data) == {"email": "fixture@example.invalid", "password": "fixture"}
            self.send_response(200)
            self.send_header("Set-Cookie", "session=fixture; Path=/; HttpOnly")
            self.end_headers()
            self.wfile.write(b"{}")
        elif self.path.startswith("/api/workspace-thumbnails/network/fixture?"):
            assert self.headers["Content-Type"] == "image/jpeg"
            assert self.headers.get("Cookie") == "session=fixture"
            query = parse_qs(urlsplit(self.path).query)
            assert query["width"] == ["1440"] and query["height"] == ["900"]
            assert query["source_updated_at"] == ["2026-10-09T00:00:00Z"]
            uploads.append(data)
            self.reply(500 if reject_upload else 200, b"{}")
        elif self.path.startswith("/api/workspace-thumbnails/app/fixture-app?"):
            query = parse_qs(urlsplit(self.path).query)
            app_uploads.append(
                {
                    "width": query["width"],
                    "height": query["height"],
                    "mounted_first": app_mounted,
                    "jpeg": data.startswith(b"\xff\xd8"),
                }
            )
            self.reply(200, b"{}")
        else:
            self.reply(404, b"{}")


ITEM = {
    "capture_path": "/workspace?existing=1",
    "region": False,
    "project_id": "fixture-project",
    "project_branch_id": "fixture-branch",
    "workspace_kind": "network",
    "workspace_id": "fixture",
    "source_updated_at": "2026-10-09T00:00:00Z",
}
# An app run page: a bar, then the app region the capture is cropped to. The
# app reports mounted a second after load, well past the settle delay, so an
# upload that follows the mount proves the worker waited for it.
APP_ITEM = {
    **ITEM,
    "capture_path": "/app-run",
    "region": True,
    "workspace_kind": "app",
    "workspace_id": "fixture-app",
}
# An app page served without the region (an older frontend): never uploaded.
APP_ITEM_WITHOUT_REGION = {**APP_ITEM, "capture_path": ITEM["capture_path"]}
APP_PAGE = """<!doctype html><html><body style="margin:0">
<div style="height:48px;background:#000">Apps</div>
<div data-snapshot-target style="height:852px;background:#146"><div id="app"></div></div>
<script>setTimeout(() => {
  document.getElementById('app').setAttribute('data-snapshot-ready', '');
  fetch('/app-mounted');
}, 1000);</script></body></html>"""
PAGE = """<!doctype html><html><body style="background:#146;text-align:center;color:white">
<h1>Screenshot browser integration</h1><button onclick="this.textContent='Clicked'">Click</button>
<iframe sandbox="allow-scripts" srcdoc="<script>
try { parent.document.cookie; parent.postMessage('unsafe', '*'); }
catch (error) { parent.postMessage('isolated', '*'); }
</script>"></iframe><script>
addEventListener('message', event => {
  if(event.source !== document.querySelector('iframe').contentWindow) return;
  fetch('/render-proof?isolation='+event.data+'&branch='+
    localStorage.getItem('lodge.projectBranch.fixture-project'));
});
</script></body></html>"""


def main() -> None:
    global reject_upload
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    os.environ.update(
        {
            "LODGE_SNAPSHOT_WEB_URL": url,
            "LODGE_SNAPSHOT_EMAIL": "fixture@example.invalid",
            "LODGE_SNAPSHOT_PASSWORD": "fixture",
            "LODGE_SNAPSHOT_SETTLE_SECONDS": "0.2",
        }
    )
    import capture

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                channel="chrome", args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
            try:
                assert browser.version == "157.0.8103.78", browser.version
                session = capture.login()
                assert capture.pending(session) == [ITEM]
                capture.capture_one(browser, session, ITEM)
                assert not browser.contexts
                assert proofs == [{"isolation": ["isolated"], "branch": ["fixture-branch"]}], proofs
                assert uploads[0].startswith(b"\xff\xd8") and len(uploads[0]) > 5000
                reject_upload = True
                try:
                    capture.capture_one(browser, session, ITEM)
                    raise AssertionError("failed upload was accepted")
                except requests.HTTPError:
                    assert not browser.contexts
                capture.capture_one(browser, session, APP_ITEM)
                assert app_uploads == [
                    {"width": ["1440"], "height": ["852"], "mounted_first": True, "jpeg": True}
                ], app_uploads
                try:
                    capture.capture_one(browser, session, APP_ITEM_WITHOUT_REGION)
                    raise AssertionError("an app page without its region was captured")
                except RuntimeError:
                    assert len(app_uploads) == 1 and not browser.contexts
                context = browser.new_context()
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url + "/workspace?observer=1")
                page.get_by_role("button", name="Click", exact=True).click()
                assert page.get_by_role("button", name="Clicked", exact=True).is_visible()
                assert not errors, errors
                context.close()
                print(
                    json.dumps(
                        {
                            "browser": browser.version,
                            "jpeg_bytes": len(uploads[0]),
                            "login_pending_capture_upload": "passed",
                            "opaque_iframe": "passed",
                            "branch_observer": "passed",
                            "interaction": "passed",
                            "upload_failure": "passed",
                            "app_region_after_mount": "passed",
                            "app_without_region_refused": "passed",
                        }
                    )
                )
            finally:
                browser.close()
        reject_upload = False
        capture.capture_isolated(ITEM)
        assert len(uploads) == 3 and uploads[-1].startswith(b"\xff\xd8")
        print("isolated supervised browser capture: passed")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    main()
