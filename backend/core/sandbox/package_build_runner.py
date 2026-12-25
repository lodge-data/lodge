"""Standalone package builder executed inside the networkless OS sandbox."""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import resource
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

from package_inventory import inventory
from package_proxy import REGISTRY_HOSTS, _line, relay


class _ProxyHandler(socketserver.BaseRequestHandler):
    server: _ProxyServer

    def handle(self) -> None:
        self.request.settimeout(30)
        try:
            first = _line(self.request).decode("ascii").strip().split()
            headers: dict[str, str] = {}
            total = 0
            while True:
                line = _line(self.request)
                total += len(line)
                if total > 16384:
                    raise ValueError("proxy headers are too large")
                if line in (b"\r\n", b"\n"):
                    break
                name, value = line.decode("ascii").split(":", 1)
                headers[name.strip().lower()] = value.strip()
            if len(first) != 3 or first[0] != "CONNECT":
                raise ValueError("only HTTPS registry requests are supported")
            host, separator, port = first[1].rpartition(":")
            if not separator or port != "443" or host not in REGISTRY_HOSTS:
                raise ValueError("registry host is not allowed")
            if not hmac.compare_digest(
                headers.get("proxy-authorization", ""), self.server.authorization
            ):
                raise ValueError("invalid registry proxy authorization")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
                upstream.settimeout(30)
                upstream.connect(self.server.broker_socket)
                upstream.sendall(json.dumps({"host": host}).encode() + b"\n")
                if _line(upstream) != b"ok\n":
                    raise OSError("registry broker refused the connection")
                self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                relay(self.request, upstream)
        except (OSError, UnicodeError, ValueError):
            try:
                self.request.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass


class _ProxyServer(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, broker_socket: str, authorization: str) -> None:
        self.broker_socket = broker_socket
        self.authorization = authorization
        self._slots = threading.BoundedSemaphore(16)
        super().__init__(("127.0.0.1", 0), _ProxyHandler)

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--broker", required=True)
    parser.add_argument("--requirements", required=True)
    parser.add_argument("--lock", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--inventory", required=True)
    args = parser.parse_args()
    for key, limit in ((resource.RLIMIT_AS, 2 * 1024**3), (resource.RLIMIT_FSIZE, 2 * 1024**3)):
        resource.setrlimit(key, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CPU, (240, 245))
    resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
    password = secrets.token_urlsafe(32)
    authorization = "Basic " + base64.b64encode(f"lodge:{password}".encode()).decode()
    with _ProxyServer(args.broker, authorization) as proxy:
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        proxy_url = f"http://lodge:{password}@127.0.0.1:{proxy.server_address[1]}"
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(Path(args.requirements).parent),
            "HTTPS_PROXY": proxy_url,
            "HTTP_PROXY": proxy_url,
            "UV_NO_CACHE": "1",
            "UV_NO_PROGRESS": "1",
            "UV_PYTHON_DOWNLOADS": "never",
        }
        common = ["uv", "--no-config", "pip"]
        commands = [
            [
                *common,
                "compile",
                "--python",
                sys.executable,
                "--index-url",
                "https://pypi.org/simple",
                "--generate-hashes",
                "--no-header",
                "--no-annotate",
                "-o",
                args.lock,
                args.requirements,
            ],
            [
                *common,
                "install",
                "--python",
                sys.executable,
                "--index-url",
                "https://pypi.org/simple",
                "--require-hashes",
                "--target",
                args.target,
                "-r",
                args.lock,
            ],
        ]
        try:
            for command in commands:
                completed = subprocess.run(command, env=env, check=False)  # noqa: S603
                if completed.returncode:
                    return completed.returncode
        finally:
            proxy.shutdown()
            thread.join(timeout=5)
    Path(args.inventory).write_text(json.dumps(inventory(Path(args.target))), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
