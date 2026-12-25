"""Outbound HTTP for a running app workspace, brokered through egress policy.

The preview iframe is served with ``connect-src 'none'``, so an app cannot
reach the network on its own. That is deliberate and stays that way: the app
renders governed project data, and a direct connection out of an opaque-origin
frame is unauditable by construction -- nothing on the server would ever see
it. Instead the app asks its host page, the host page asks here, and this
module answers with the same allowlist that governs sandboxed Python.

Authority is the project allowlist and nothing else. There is no conversation
to attach an approval to: an app is a durable artifact that any operator with
project access can open, so a host someone approved once in a chat must not
become quietly reachable from every dashboard built afterwards. An operator
who wants a host adds it to the project.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Callable

import lodge_egress

from backend.core.sandbox import egress
from backend.core.sandbox.egress_policy import project_egress_allowlist

logger = logging.getLogger(__name__)

MAX_URL_CHARS = 2_000
MAX_REQUEST_BODY_BYTES = 128 * 1024
MAX_RESPONSE_BODY_CHARS = 512 * 1024
# The byte ceiling handed to lodge_egress.fetch. Larger than the character cap
# because one character can decode from up to four bytes, so a smaller value
# here would truncate valid UTF-8 short of the limit we advertise.
MAX_RESPONSE_BODY_BYTES = MAX_RESPONSE_BODY_CHARS * 4
MAX_REQUEST_HEADERS = 20
MAX_HEADER_VALUE_CHARS = 1_000
FETCH_TIMEOUT_SECONDS = 20.0

# Wider than lodge_egress.ALLOWED_METHODS, which is deliberately read-only for the
# Python sandbox. Passed explicitly to lodge_egress.fetch so this widening applies to
# this caller alone and the sandbox's own default is untouched.
ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})

# Credential headers an app must never set. It has none to legitimately spend:
# it runs on an opaque origin with no access to the operator's session, and
# source files must not contain keys. Allowing these would only create
# somewhere for a leaked secret to be sent. Unioned with the transport's own
# forbidden set so a header added there is refused here too, with a message
# written for an app author rather than for a sandbox.
BLOCKED_REQUEST_HEADERS = lodge_egress.FORBIDDEN_REQUEST_HEADERS | frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authenticate",
        "set-cookie",
        "www-authenticate",
    }
)

# What comes back. Deliberately not the whole header set: an upstream
# Set-Cookie handed to app code is a tracking channel the operator never
# agreed to, and nothing an app renders needs the rest.
RETURNED_RESPONSE_HEADERS = frozenset({"content-type", "content-length"})


class AppFetchRefused(Exception):
    """A request policy will not attempt. Carries the reason for the app."""


@dataclass
class _Verdict:
    """The most recent authorization, kept so a refusal can name its host."""

    decision: Any = None


def _refusal(last: _Verdict, exc: lodge_egress.EgressError | None) -> str:
    """Phrase a refusal for an app author.

    ``egress`` writes its reasons for the Python sandbox and its operator
    ("this run has no operator to ask", "sandboxed code may only reach public
    hosts"), which is the wrong audience and the wrong remedy here. Where the
    host is known, say what to change; otherwise pass the transport's message
    through rather than inventing one.
    """

    decision = last.decision
    if decision is None or decision.allowed:
        return str(exc) if exc is not None else "The request was refused."
    if decision.outcome == egress.REFUSE and "private network" in decision.reason:
        return (
            f"{decision.host} resolves inside the private network and cannot be "
            "reached from an app."
        )
    return (
        f"{decision.host} is not on this project's allowed hosts. Add it to the "
        "project's allowed hosts to let apps in this project reach it."
    )


@dataclass(frozen=True)
class AppFetchResult:
    status: int
    url: str
    headers: dict[str, str]
    body: str
    truncated: bool


def _validated_url(url: Any) -> str:
    # Scheme, userinfo, and host shape are left to lodge_egress.parse_target, which
    # authorize() calls anyway. A second predicate here would be one more thing
    # to keep in step with it for no gain.
    if not isinstance(url, str) or not url.strip():
        raise AppFetchRefused("fetch requires a url.")
    if len(url) > MAX_URL_CHARS:
        raise AppFetchRefused(f"url must be at most {MAX_URL_CHARS} characters.")
    return url.strip()


def _validated_method(method: Any) -> str:
    if method is None:
        return "GET"
    if not isinstance(method, str):
        raise AppFetchRefused("method must be a string.")
    normalized = method.upper()
    if normalized not in ALLOWED_METHODS:
        raise AppFetchRefused(
            "method must be one of " + ", ".join(sorted(ALLOWED_METHODS)) + "."
        )
    return normalized


def _validated_app_headers(headers: Any) -> dict[str, str]:
    if headers is None:
        return {}
    if not isinstance(headers, dict):
        raise AppFetchRefused("headers must be an object.")
    if len(headers) > MAX_REQUEST_HEADERS:
        raise AppFetchRefused(f"at most {MAX_REQUEST_HEADERS} headers may be sent.")
    cleaned: dict[str, str] = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise AppFetchRefused("header names and values must be strings.")
        if name.lower() in BLOCKED_REQUEST_HEADERS:
            raise AppFetchRefused(
                f"{name} may not be set by an app. Credentials do not belong in "
                "app source, and an app has no session of its own to spend."
            )
        if len(value) > MAX_HEADER_VALUE_CHARS:
            raise AppFetchRefused(
                f"{name} must be at most {MAX_HEADER_VALUE_CHARS} characters."
            )
        cleaned[name] = value
    return cleaned


def _validated_body(body: Any) -> bytes | None:
    if body is None:
        return None
    if not isinstance(body, str):
        raise AppFetchRefused("body must be a string; serialize JSON before sending.")
    encoded = body.encode("utf-8")
    if len(encoded) > MAX_REQUEST_BODY_BYTES:
        raise AppFetchRefused(
            f"body must be at most {MAX_REQUEST_BODY_BYTES} bytes."
        )
    return encoded


def app_fetch(
    session_factory: Callable[[], Any],
    project_id: uuid.UUID,
    *,
    url: Any,
    method: Any = None,
    headers: Any = None,
    body: Any = None,
) -> AppFetchResult:
    """Perform one allowlisted request on behalf of a running app.

    Raises :class:`AppFetchRefused` for anything policy declines, with a
    message the app can render: an app that fails silently is worse than one
    that says the host is not allowed, because the operator is the person who
    can fix it and only a stated reason tells them how.
    """

    target = _validated_url(url)
    request_method = _validated_method(method)
    request_headers = _validated_app_headers(headers)
    request_body = _validated_body(body)
    if request_body is not None and request_method in {"GET", "HEAD"}:
        raise AppFetchRefused(f"a {request_method} request may not carry a body.")

    allowlist = project_egress_allowlist(session_factory, project_id)
    # One authorizer, used for the first URL and for every redirect hop. It
    # must return a real bool: lodge_egress.fetch reads the answer as a condition,
    # so returning the decision object itself would be permanently truthy and
    # would silently disable the redirect gate.
    last = _Verdict()

    def authorize(candidate: str) -> bool:
        decision = egress.authorize(
            candidate,
            # There is no conversation behind an app, so the project allowlist
            # is the whole of the authority. See the module docstring.
            conversation_id=f"app-workspace:{project_id}",
            unattended=True,
            project_allowlist=allowlist,
        )
        last.decision = decision
        return decision.allowed

    # Decided before a socket is opened. lodge_egress.fetch would refuse this same
    # URL through the same authorizer, but only after building a client, and
    # its message is written for the Python sandbox rather than an app author.
    try:
        if not authorize(target):
            raise AppFetchRefused(_refusal(last, None))
    except lodge_egress.EgressError as exc:
        # A URL parse_target cannot make sense of: malformed, not http(s), or
        # carrying userinfo.
        raise AppFetchRefused(str(exc)) from exc

    try:
        result = lodge_egress.fetch(
            target,
            authorizer=authorize,
            method=request_method,
            headers=request_headers,
            body=request_body,
            allowed_methods=ALLOWED_METHODS,
            timeout_seconds=FETCH_TIMEOUT_SECONDS,
            # Bound the read at what we are willing to keep. lodge_egress.fetch
            # streams and stops, so this is the difference between reading
            # 512KB and reading 8MB in order to throw most of it away.
            max_bytes=MAX_RESPONSE_BODY_BYTES,
        )
    except lodge_egress.EgressError as exc:
        raise AppFetchRefused(_refusal(last, exc)) from exc
    except Exception as exc:  # noqa: BLE001 - an upstream failure is app-visible
        host = last.decision.host if last.decision else "the host"
        # The reason is logged, not returned: an httpx error can carry resolved
        # addresses and TLS chain detail, and this string reaches app code and
        # the agent's diagnostics.
        logger.info("app fetch to %s failed", host, exc_info=True)
        raise AppFetchRefused(f"The request to {host} failed.") from exc

    text = result.body.decode("utf-8", errors="replace")
    truncated = result.truncated
    if len(text) > MAX_RESPONSE_BODY_CHARS:
        text = text[:MAX_RESPONSE_BODY_CHARS]
        truncated = True

    # Recorded on success, not only on failure. The allowlist is a preventive
    # control; without a record of what actually left, an operator who later
    # asks "what did that app send, and where" has nothing to read. The final
    # URL is logged rather than the requested one, because a redirect means
    # they can differ.
    logger.info(
        "app fetch project=%s method=%s url=%s status=%s bytes=%s truncated=%s",
        project_id,
        request_method,
        result.url,
        result.status,
        len(result.body),
        truncated,
    )

    return AppFetchResult(
        status=result.status,
        url=result.url,
        headers={
            name: value
            for name, value in result.headers.items()
            if name.lower() in RETURNED_RESPONSE_HEADERS
        },
        body=text,
        truncated=truncated,
    )


__all__ = [
    "ALLOWED_METHODS",
    "BLOCKED_REQUEST_HEADERS",
    "MAX_RESPONSE_BODY_CHARS",
    "AppFetchRefused",
    "AppFetchResult",
    "app_fetch",
]
