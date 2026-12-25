"""Source for ``lodge_net``, the sandbox-side half of brokered egress.

This file is not imported by the backend. Its text is staged into the
session's runner directory as ``lodge_net/__init__.py`` so authored code
can ``from lodge_net import fetch``. It therefore has to stand alone:
standard library only, no Lodge imports, and no assumption that anything
outside the jail is reachable -- because nothing is.

Kept as a real module rather than a string literal so it is linted,
reviewed, and diffable like the rest of the codebase.
"""

LODGE_NET_SOURCE = '''"""Fetch a URL from inside the sandbox, subject to operator approval.

There is no network in here. ``fetch`` hands a URL to the Lodge broker
over a unix socket; the broker checks it against the hosts approved for
this chat, asks the operator when the host is new, and performs the
request itself.

A call can therefore block while someone decides. It can also fail
because they declined, because nobody was watching an unattended run, or
because the host resolves inside a private network -- all of which come
back as :class:`FetchError` with the reason.
"""

import base64
import json
import os
import socket

__all__ = ["fetch", "FetchError", "Response"]

_SOCKET_ENV = "LODGE_EGRESS_SOCKET"

# Generous: the wait includes however long an operator takes to answer
# the approval prompt, and the broker applies its own bounds.
_TIMEOUT_SECONDS = 660.0


class FetchError(Exception):
    """A request that was refused, declined, or could not be made."""


class Response:
    def __init__(self, status, url, headers, content, truncated):
        self.status = status
        self.url = url
        self.headers = headers
        self.content = content
        self.truncated = truncated

    @property
    def text(self):
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)

    def __repr__(self):
        note = " (truncated)" if self.truncated else ""
        return "<Response %s %s %d bytes%s>" % (
            self.status,
            self.url,
            len(self.content),
            note,
        )


def fetch(url, method="GET", headers=None, timeout=_TIMEOUT_SECONDS):
    """Read ``url`` through the broker and return a :class:`Response`.

    Only GET and HEAD are accepted. Durable or remote mutations belong
    behind governed Lodge tools, not the read-only egress broker.
    """
    path = os.environ.get(_SOCKET_ENV, "")
    if not path:
        raise FetchError(
            "network access is not available in this session. The Lodge "
            "egress broker was not started for this run."
        )

    payload = json.dumps(
        {"url": url, "method": method, "headers": dict(headers or {})}
    )

    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.settimeout(timeout)
    try:
        conn.connect(path)
        conn.sendall(payload.encode("utf-8") + b"\\n")
        chunks = []
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
            if chunk.endswith(b"\\n"):
                break
    except socket.timeout:
        raise FetchError("the fetch timed out waiting for the Lodge broker")
    except OSError as exc:
        raise FetchError("could not reach the Lodge broker: %s" % exc)
    finally:
        conn.close()

    raw = b"".join(chunks).strip()
    if not raw:
        raise FetchError("the Lodge broker closed the connection without replying")
    try:
        reply = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise FetchError("the Lodge broker sent a malformed reply")

    if not reply.get("ok"):
        raise FetchError(reply.get("error") or "the request was refused")

    return Response(
        status=reply.get("status"),
        url=reply.get("url") or url,
        headers=reply.get("headers") or {},
        content=base64.b64decode(reply.get("body_b64") or ""),
        truncated=bool(reply.get("truncated")),
    )
'''


def stage_lodge_net(runner_dir) -> None:
    """Write ``lodge_net`` into a session's runner directory.

    Staged unconditionally rather than on demand: the package is inert
    without the socket env var, so a session with no broker simply gets a
    ``fetch`` that explains why there is no network.
    """
    pkg = runner_dir / "lodge_net"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(LODGE_NET_SOURCE, encoding="utf-8")
