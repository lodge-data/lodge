"""The one way out of the sandbox: a brokered fetch over a unix socket.

Sandboxed code has no network namespace, so it cannot open a socket to
anywhere. What it can do is write a request to a unix socket bind-mounted into the
jail at a fixed short path. This module is the other end.

The socket lives in /tmp rather than the session root: session roots are
already past the AF_UNIX length limit on a macOS dev host, so it is bound
short and bind-mounted in explicitly (see os_launch extra_binds), after
--tmpfs /tmp so the fresh tmpfs cannot mask it.

The broker runs on the host, in a thread, for exactly the lifetime of one
``run_python`` execution. It authorizes each request, raises an operator
prompt when a host is new, and performs the fetch itself. Sandboxed code
never holds a connection to anything but this socket.

Why a thread and not the event loop: the executor already blocks on a
subprocess, and a request may block for minutes waiting on an operator.
Serving from a thread keeps that wait off the loop entirely, and
``approvals.wait_for_decision_blocking`` exists for exactly this caller.

The protocol is newline-delimited JSON, one request per connection. There
is no session, no keep-alive, and no way to name anything but a URL: the
narrower the surface, the less there is to get wrong on the side of the
boundary that runs authored code.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import socket
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

import lodge_egress

from backend.core.agent import approvals
from backend.core.sandbox import egress
from backend.core.sandbox.os_launch import (
    RUNNER_JOBS_DIR_ENV,
    RUNNER_SOCKET_ENV,
)

logger = logging.getLogger(__name__)

SOCKET_ENV = "LODGE_EGRESS_SOCKET"


def default_socket_path() -> Path:
    """A short, unique socket path.

    Deliberately NOT inside the session directory. Session roots are
    already 114 bytes on a macOS dev host -- over the AF_UNIX limit
    before a filename is appended -- so the socket lives at the shortest
    stable location available and is bind-mounted into the jail at the
    same path instead.
    """
    if os.environ.get(RUNNER_SOCKET_ENV, "").strip():
        # The API and dedicated runner containers share this volume. A
        # socket in the API container's /tmp is invisible to the runner;
        # placing it at the shared root makes the same AF_UNIX inode
        # available for the runner to bind into the job's bwrap jail.
        root = Path(os.environ.get(RUNNER_JOBS_DIR_ENV, "/sandbox-jobs"))
    else:
        root = Path(tempfile.gettempdir() if os.name == "nt" else "/tmp")
    return root / f"lge-{uuid.uuid4().hex[:12]}.sock"


# One request line cannot be longer than this. A megabyte of URL is not a
# real request, and an unbounded readline on a socket the sandbox controls
# is a memory exhaustion primitive.
_MAX_REQUEST_BYTES = 64 * 1024

_ACCEPT_POLL_SECONDS = 0.5

# AF_UNIX paths are capped by the kernel (104 bytes on macOS/BSD, 108 on
# Linux) and the failure is a bare OSError from bind() that says nothing
# about which path was too long. Checked explicitly so a deployment with
# a deep session root gets an answer instead of a riddle.
_MAX_SOCKET_PATH_BYTES = 100


class EgressBrokerError(Exception):
    """The broker could not be started at all."""


class EgressBroker:
    """Serves brokered fetches for one sandbox execution.

    Use as a context manager: the socket exists only while the sandbox
    that may use it is running, and is unlinked on the way out whether or
    not the run succeeded.
    """

    def __init__(
        self,
        *,
        socket_path: Path,
        conversation_id: uuid.UUID,
        unattended: bool,
        project_allowlist: frozenset[str] = frozenset(),
    ) -> None:
        self.socket_path = socket_path
        self._conversation_id = conversation_id
        self._unattended = unattended
        self._project_allowlist = project_allowlist
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        #: Hosts actually reached, for the tool result. An operator who
        #: approved one host should be able to see what the run did with
        #: it without reading the transcript.
        self.hosts_fetched: list[str] = []

    def __enter__(self) -> EgressBroker:
        encoded = str(self.socket_path).encode()
        if len(encoded) > _MAX_SOCKET_PATH_BYTES:
            raise EgressBrokerError(
                f"egress socket path is {len(encoded)} bytes, over the "
                f"{_MAX_SOCKET_PATH_BYTES}-byte AF_UNIX limit: "
                f"{self.socket_path}. Configure a shorter run_python "
                "session root."
            )
        self.socket_path.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        # Bind before chmod so there is never a window where the socket
        # exists with default permissions.
        server.bind(str(self.socket_path))
        # Group access: a capability-dropped job reaches it through the jobs gid.
        os.chmod(self.socket_path, 0o660)  # nosec B103 - jobs group only; no world access
        server.listen(4)
        server.settimeout(_ACCEPT_POLL_SECONDS)
        self._server = server
        self._thread = threading.Thread(target=self._serve, name="lodge-egress-broker", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._server is not None:
            self._server.close()
        if self._thread is not None:
            # Bounded: accept() wakes every _ACCEPT_POLL_SECONDS, and an
            # in-flight approval wait is capped by the approval timeout.
            self._thread.join(timeout=5.0)
        self.socket_path.unlink(missing_ok=True)

    # --- serving --------------------------------------------------------

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._server.accept()  # type: ignore[union-attr]
            except socket.timeout:
                continue
            except OSError:
                # Socket closed under us by __exit__; that is the exit path.
                return
            with conn:
                try:
                    self._handle(conn)
                except Exception:
                    logger.exception("egress broker failed handling a request")
                    _send(conn, {"ok": False, "error": "broker failure"})

    def _handle(self, conn: socket.socket) -> None:
        raw = _read_line(conn, _MAX_REQUEST_BYTES)
        if raw is None:
            _send(conn, {"ok": False, "error": "request too large or malformed"})
            return
        try:
            request = json.loads(raw)
        except ValueError:
            _send(conn, {"ok": False, "error": "request was not valid JSON"})
            return
        if not isinstance(request, dict):
            _send(conn, {"ok": False, "error": "request must be an object"})
            return

        url = str(request.get("url") or "")
        method = str(request.get("method") or "GET").upper()
        headers = request.get("headers") or {}
        if not isinstance(headers, dict):
            headers = {}

        try:
            result = self._fetch(url, method=method, headers=headers)
        except lodge_egress.EgressError as exc:
            _send(conn, {"ok": False, "error": str(exc)})
            return

        _send(
            conn,
            {
                "ok": True,
                "status": result.status,
                "url": result.url,
                "headers": dict(result.headers),
                "body_b64": base64.b64encode(result.body).decode("ascii"),
                "truncated": result.truncated,
            },
        )

    # --- policy ---------------------------------------------------------

    def _fetch(self, url: str, *, method: str, headers: dict) -> lodge_egress.FetchResult:
        result = lodge_egress.fetch(
            url,
            authorizer=self._authorize,
            method=method,
            headers={str(k): str(v) for k, v in headers.items()},
        )
        host = lodge_egress.parse_target(result.url)
        if host not in self.hosts_fetched:
            self.hosts_fetched.append(host)
        return result

    def _authorize(self, url: str) -> bool:
        """Authorize one hop, prompting the operator when the host is new.

        Called for the first request and again for every redirect target,
        so a prompt here can happen part-way through a fetch. That is
        intended: the operator is asked about the host actually being
        reached, not the one originally typed.
        """
        decision = egress.authorize(
            url,
            conversation_id=str(self._conversation_id),
            unattended=self._unattended,
            project_allowlist=self._project_allowlist,
        )
        if decision.allowed:
            return True
        if decision.outcome == egress.REFUSE:
            raise lodge_egress.EgressError(decision.reason)

        request = approvals.create_request(
            self._conversation_id,
            kind="network_host",
            subject=decision.host,
            reason=f"The agent's code wants to fetch {url}",
            tool="run_python",
            details=[
                {"label": "Host", "value": decision.host},
                {"label": "URL", "value": url},
            ],
            # Reading a public page changes nothing on the operator's
            # side, which is what this flag describes.
            reversible=True,
        )
        outcome = approvals.wait_for_decision_blocking(request)
        if not outcome.approved:
            raise lodge_egress.EgressError(
                f"operator did not approve access to {decision.host} ({outcome.decision})"
            )
        if outcome.remember:
            egress.allow_for_conversation(str(self._conversation_id), decision.host)
        return True


def _read_line(conn: socket.socket, limit: int) -> str | None:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = conn.recv(4096)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
        if b"\n" in chunk:
            break
    raw = b"".join(chunks).split(b"\n", 1)[0]
    if not raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _send(conn: socket.socket, payload: dict[str, Any]) -> None:
    with contextlib.suppress(OSError):
        conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
