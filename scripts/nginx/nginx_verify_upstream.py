"""The real nginx verifier's minimal upstream, including bounded upload probes."""

import http.server
import threading

from nginx_verify_public_apps import EMBED_ORIGIN, EMBEDDED_LINK, FAILING_LINK, FRAME_POLICY_PATH
from nginx_verify_uploads import receive_upload


class StubUpstream(threading.Thread):
    """Answer the handful of paths the smoke reaches through nginx.

    The point is not to simulate the API. It is to let the edge tier be
    exercised end to end without twenty containers and six gigabytes of images,
    because the failures worth catching here live in nginx, not in the app.
    """

    def __init__(self, port: int) -> None:
        super().__init__(daemon=True)
        self.port = port

        owner = self
        self.upload_started = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PUT(self) -> None:  # noqa: N802
                receive_upload(self, owner.upload_started)

            def do_OPTIONS(self) -> None:  # noqa: N802  (http.server's interface)
                # A CORS preflight: the API answers it, so nginx must pass it on.
                self.send_response(204)
                self.send_header("X-Stub-Method", "OPTIONS")
                self.send_header("X-Stub-Origin", self.headers.get("Origin", ""))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802  (http.server's interface)
                if self.path.startswith(FRAME_POLICY_PATH):
                    self._frame_policy()
                    return
                body = b'{"status":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Server-Timing", "total;dur=1.5")
                # Lets the edge checks see what nginx forwarded.
                forwarded = [
                    name
                    for name in (
                        "Cookie",
                        "Authorization",
                        "Referer",
                        "X-Tenant-Id",
                        "X-Lodge-Branch-Id",
                    )
                    if self.headers.get(name)
                ]
                self.send_header("X-Stub-Forwarded", ",".join(forwarded) or "none")
                self.send_header("X-Stub-Forwarded-For", self.headers.get("X-Forwarded-For", ""))
                self.send_header("X-Stub-Origin", self.headers.get("Origin", ""))
                self.send_header("X-Stub-Cookie", self.headers.get("Cookie", ""))
                self.send_header("X-Stub-Path", self.path)
                self.send_header("X-Stub-Host", self.headers.get("Host", ""))
                self.send_header("X-Stub-Real-Ip", self.headers.get("X-Real-IP", ""))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _frame_policy(self) -> None:
                # The API's answer for the hosted page's frame policy: extra
                # origins for one link, a failure for another, none otherwise.
                uri = self.headers.get("X-Original-URI", "")
                if uri.startswith(f"/a/{FAILING_LINK}"):
                    self.send_response(500)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                origins = EMBED_ORIGIN if uri.startswith(f"/a/{EMBEDDED_LINK}") else ""
                self.send_response(204)
                self.send_header("X-Lodge-Frame-Ancestors", origins)
                self.end_headers()

            def log_message(self, *_args) -> None:
                return

        self.server = http.server.HTTPServer(("127.0.0.1", port), Handler)

    def run(self) -> None:
        self.server.serve_forever()

    def stop(self) -> None:
        self.server.shutdown()
