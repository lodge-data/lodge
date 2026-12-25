"""Constrained registry access for isolated Python package builds."""

from __future__ import annotations

import ipaddress
import json
import os
import select
import socket
import socketserver
import threading
from pathlib import Path

REGISTRY_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org"})
_MAX_HEADER_BYTES = 16384
_TIMEOUT = 30


def _line(sock: socket.socket) -> bytes:
    data = bytearray()
    while not data.endswith(b"\n"):
        if len(data) >= _MAX_HEADER_BYTES:
            raise ValueError("registry proxy request is too large")
        chunk = sock.recv(1)
        if not chunk:
            raise OSError("registry proxy connection closed")
        data.extend(chunk)
    return bytes(data)


def relay(left: socket.socket, right: socket.socket) -> None:
    sockets = (left, right)
    while True:
        readable, _, _ = select.select(sockets, [], [], _TIMEOUT)
        if not readable:
            return
        for source in readable:
            data = source.recv(65536)
            if not data:
                return
            (right if source is left else left).sendall(data)


def _connect_registry(host: str) -> socket.socket:
    if host not in REGISTRY_HOSTS:
        raise ValueError("package registry host is not allowed")
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("package registry did not resolve to public addresses")
    errors: list[OSError] = []
    for family, socktype, proto, _, address in addresses:
        connection = socket.socket(family, socktype, proto)
        connection.settimeout(_TIMEOUT)
        try:
            connection.connect(address)
            return connection
        except OSError as exc:
            errors.append(exc)
            connection.close()
    raise OSError("package registry is unavailable") from errors[-1]


class _BrokerHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(_TIMEOUT)
        try:
            request = json.loads(_line(self.request))
            if not isinstance(request, dict) or set(request) != {"host"}:
                raise ValueError("invalid registry proxy request")
            with _connect_registry(request["host"]) as upstream:
                self.request.sendall(b"ok\n")
                relay(self.request, upstream)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            try:
                self.request.sendall(b"error\n")
            except OSError:
                pass


class _BrokerServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str) -> None:
        self._slots = threading.BoundedSemaphore(16)
        self._active: set[socket.socket] = set()
        self._active_lock = threading.Lock()
        super().__init__(path, _BrokerHandler)

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        with self._active_lock:
            self._active.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._active_lock:
                self._active.discard(request)
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._active_lock:
                self._active.discard(request)
            self._slots.release()

    def close_active(self) -> None:
        with self._active_lock:
            sockets = list(self._active)
        for connection in sockets:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()


class RegistryBroker:
    """Expose a short-lived registry-only socket to one sandbox job."""

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path
        self._server: _BrokerServer | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> RegistryBroker:
        server = _BrokerServer(str(self.socket_path))
        # Group access: a capability-dropped build reaches it through the jobs gid.
        os.chmod(self.socket_path, 0o660)  # nosec B103 - jobs group only; no world access
        self._server = server
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        if self._server:
            self._server.shutdown()
            self._server.close_active()
            self._server.server_close()
        if self._thread:
            self._thread.join(timeout=5)
        self.socket_path.unlink(missing_ok=True)
