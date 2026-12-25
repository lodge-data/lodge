#!/usr/bin/env python3
"""Exercise inference and ordinary API deadlines in the complete edge config.

Timeouts are compressed from seconds to milliseconds, including nginx's implicit
60-second default. Location selection, headers and rate limits remain unchanged.
"""

from __future__ import annotations

import contextlib
import http.client
import http.server
import json
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import nginx_verify as edge


class DelayedAPI(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        reply = json.dumps(
            {
                "body": body.decode(),
                "headers": {
                    name: self.headers.get(name)
                    for name in ("Authorization", "X-Tenant-Id", "Idempotency-Key")
                },
            }
        ).encode()
        time.sleep(0.2)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        # The ordinary API control deliberately expires before this write.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(reply)

    def log_message(self, *_args) -> None:
        return


def main() -> int:
    if not shutil.which("nginx"):
        raise RuntimeError("nginx is required for the real routing check")
    process = None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), DelayedAPI)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="lodge-inference-edge-") as directory:
            sandbox = Path(directory)
            assert edge.make_cert(sandbox), "openssl is required for the edge fixture"
            https_port, http_port = edge.free_port(), edge.free_port()
            conf = edge.build_config(sandbox, https_port, http_port, server.server_port)
            for config in sandbox.rglob("*.conf"):
                value = re.sub(
                    r"(proxy_(?:read|send)_timeout\s+)(\d+)s;",
                    r"\g<1>\2ms;",
                    config.read_text(),
                )
                if config == conf:
                    value = value.replace("http {", "http {\n    proxy_read_timeout 60ms;", 1)
                config.write_text(value)
            subprocess.run(["nginx", "-t", "-c", str(conf)], check=True, capture_output=True)
            process = subprocess.Popen(
                ["nginx", "-c", str(conf), "-g", "daemon off;"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            until = time.monotonic() + 5
            while True:
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", https_port)) == 0:
                        break
                assert process.poll() is None, "nginx exited before listening"
                assert time.monotonic() < until, "nginx never opened its fixture port"
                time.sleep(0.02)
            body = '{"rows":[{"text":"complete inference input"}]}'
            headers = {
                "Authorization": "Bearer verification-fixture",
                "X-Tenant-Id": "verification-tenant",
                "Idempotency-Key": "verification-request",
                "Content-Type": "application/json",
            }
            for host in (edge.APEX, edge.CUSTOM):
                connection = http.client.HTTPSConnection(
                    "127.0.0.1", https_port, context=ssl._create_unverified_context(), timeout=3
                )
                connection.request(
                    "POST",
                    "/api/model-deployments/fixture/infer",
                    body,
                    {**headers, "Host": host},
                )
                response = connection.getresponse()
                payload = response.read()
                assert response.status == 200, (host, response.status, payload)
                decoded = json.loads(payload)
                assert decoded["body"] == body
                assert decoded["headers"] == {key: headers[key] for key in decoded["headers"]}
                connection.close()
                control = http.client.HTTPSConnection(
                    "127.0.0.1", https_port, context=ssl._create_unverified_context(), timeout=3
                )
                control.request("POST", "/api/ordinary-control", body, {**headers, "Host": host})
                response = control.getresponse()
                response.read()
                assert response.status == 504, (host, response.status)
                control.close()
                print(
                    f"{host}: inference completes with full identity/body; ordinary deadline holds"
                )
            return 0
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == "__main__":
    raise SystemExit(main())
