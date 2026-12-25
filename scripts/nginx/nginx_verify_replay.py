#!/usr/bin/env python3
"""Exercise the real nginx configuration against failing and slow API replicas.

The upstream server parameters come from the deploy script that writes the
production upstream (``scripts/lib/api-blue-green.sh``), so this checks the
policy prod runs:

- a replica that drops connections answers 502, the request is never replayed
  on another replica, and the replica is ejected once it keeps failing;
- one request that outruns the gateway's read timeout answers 504 but does not
  eject an otherwise healthy replica.
"""

from __future__ import annotations

import http.server
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from nginx_verify import APEX, build_config, free_port, make_cert, request

BLUE_GREEN = Path(__file__).resolve().parents[1] / "lib" / "api-blue-green.sh"
#: Shortened in the sandbox so a slow request trips it in about a second.
_TEST_READ_TIMEOUT = "1s"


def production_server_params() -> str:
    match = re.search(r"^API_UPSTREAM_SERVER_PARAMS='([^']+)'$", BLUE_GREEN.read_text(), re.M)
    if match is None:
        raise RuntimeError(f"API_UPSTREAM_SERVER_PARAMS not found in {BLUE_GREEN}")
    return match.group(1)


def production_max_fails(params: str) -> int:
    match = re.search(r"\bmax_fails=(\d+)\b", params)
    if match is None:
        raise RuntimeError(f"no max_fails in {params!r}")
    return int(match.group(1))


Behavior = Callable[[http.server.BaseHTTPRequestHandler, int], None]


def _serve(hits: dict[str, int], name: str, behave: Behavior) -> http.server.HTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            hits[name] += 1
            behave(self, hits[name])

        def log_message(self, *_args) -> None:
            return

    return http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def _ok(handler: http.server.BaseHTTPRequestHandler, _hit: int) -> None:
    handler.send_response(200)
    handler.send_header("Content-Length", "0")
    handler.end_headers()


def _drop(handler: http.server.BaseHTTPRequestHandler, _hit: int) -> None:
    handler.connection.shutdown(socket.SHUT_RDWR)
    handler.connection.close()


def _slow_once(handler: http.server.BaseHTTPRequestHandler, hit: int) -> None:
    if hit == 1:
        time.sleep(2.5)
    _ok(handler, hit)


def _run_nginx(
    preferred: http.server.HTTPServer,
    other: http.server.HTTPServer,
    params: str,
    shorten_read_timeout: bool,
    exercise: Callable[[int], None],
) -> None:
    servers = (preferred, other)
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for thread in threads:
        thread.start()
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix="lodge-nginx-replay-") as directory:
            sandbox = Path(directory)
            if not make_cert(sandbox):
                raise RuntimeError("could not create test certificate")
            https_port, http_port = free_port(), free_port()
            conf = build_config(sandbox, https_port, http_port, preferred.server_port)
            if shorten_read_timeout:
                text = conf.read_text()
                api_timeout = "proxy_read_timeout    60s;"
                if text.count(api_timeout) != 1:
                    raise RuntimeError("expected exactly one /api/ proxy_read_timeout of 60s")
                conf.write_text(
                    text.replace(api_timeout, f"proxy_read_timeout {_TEST_READ_TIMEOUT};")
                )
            # The real config still owns retry policy; only its runtime upstream
            # is replaced, as it is in production when a slot is selected. The
            # weight makes the first replica the deterministic first pick.
            (sandbox / "api-upstream.conf").write_text(
                "upstream lodge_api {\n"
                "    zone lodge_api 256k;\n"
                f"    server 127.0.0.1:{preferred.server_port} weight=1000 {params};\n"
                f"    server 127.0.0.1:{other.server_port} {params};\n"
                "}\n"
            )
            subprocess.run(["nginx", "-t", "-c", str(conf)], check=True, capture_output=True)
            process = subprocess.Popen(  # noqa: S603 -- fixed executable and generated config
                ["nginx", "-c", str(conf), "-g", "daemon off;"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(50):
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", https_port)) == 0:
                        break
                time.sleep(0.1)
            else:
                raise RuntimeError("nginx did not start")
            exercise(https_port)
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for server in servers:
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join(timeout=5)


def verify_dead_replica_is_ejected_without_replay(params: str) -> None:
    max_fails = production_max_fails(params)
    hits = {"failing": 0, "other": 0}
    failing = _serve(hits, "failing", _drop)
    other = _serve(hits, "other", _ok)

    def exercise(port: int) -> None:
        for attempt in range(1, max_fails + 1):
            status, _headers = request(APEX, port, "/api/replay-test")
            if status != 502 or hits != {"failing": attempt, "other": 0}:
                raise AssertionError(
                    f"failed request {attempt} was replayed: status={status}, hits={hits}"
                )
        status, _headers = request(APEX, port, "/api/replay-test")
        if status != 200 or hits != {"failing": max_fails, "other": 1}:
            raise AssertionError(f"a dead replica was not ejected: status={status}, hits={hits}")

    _run_nginx(failing, other, params, shorten_read_timeout=False, exercise=exercise)
    print(
        f"failed API requests were not replayed; after {max_fails} failures the dead "
        "replica was ejected and the next request reached a healthy one"
    )


def verify_one_slow_request_does_not_eject(params: str) -> None:
    hits = {"slow": 0, "other": 0}
    slow = _serve(hits, "slow", _slow_once)
    other = _serve(hits, "other", _ok)

    def exercise(port: int) -> None:
        status, _headers = request(APEX, port, "/api/slow-test")
        if status != 504 or hits != {"slow": 1, "other": 0}:
            raise AssertionError(f"slow request: status={status}, hits={hits}")
        status, _headers = request(APEX, port, "/api/slow-test")
        if status != 200 or hits != {"slow": 2, "other": 0}:
            raise AssertionError(
                f"one read timeout ejected a healthy replica: status={status}, hits={hits}"
            )

    _run_nginx(slow, other, params, shorten_read_timeout=True, exercise=exercise)
    print("one read timeout answered 504 and left the replica in rotation")


def main() -> int:
    if not shutil.which("nginx") or not shutil.which("openssl"):
        raise RuntimeError("nginx and openssl are required for replay verification")
    params = production_server_params()
    verify_dead_replica_is_ejected_without_replay(params)
    verify_one_slow_request_does_not_eject(params)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
