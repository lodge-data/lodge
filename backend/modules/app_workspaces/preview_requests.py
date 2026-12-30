"""Pending preview runs the agent asked for, waiting for a browser to claim them.

The agent can save source and ask for a run, but only a browser can compile and
mount the app. A run used to reach the browser only as a side effect of a chat
block rendering live, so a run requested from a background goal continuation,
or from a turn the browser loaded from history, reached nothing, and the agent
kept asking for runs that could never happen.

A request is now recorded here. Any mounted app workspace for the same branch
claims it and runs that revision, whether or not chat is streaming. The agent
reads the request back to tell "nobody has the app open" apart from "the run is
in progress", instead of retrying either way.

Storage is Redis beside the diagnostics slot, branch-namespaced the same way,
because a request describes one revision on one branch and expires with it.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

import backend.core.clients.redis as redis_client
from backend.core.project_branches.namespace import branch_mutable_key

logger = logging.getLogger(__name__)

# Long enough that an operator who opens the app after the agent gave up still
# gets the requested run; matches the diagnostics report lifetime.
REQUEST_TTL_SECONDS = 60 * 60
# A claim that has produced no report after this long is treated as abandoned
# (the claiming tab closed mid-run), so another mounted workspace may run it.
CLAIM_LEASE_SECONDS = 60
# How long an unclaimed request may sit before the agent is told no browser has
# the app open. Several browser poll intervals, so one slow poll is not misread.
UNCLAIMED_GRACE_SECONDS = 10

# Claim the request for the current revision. A request for an older revision
# can never run (the browser only runs the saved revision), so it is dropped.
_CLAIM_SCRIPT = """
local current = redis.call('GET', KEYS[1])
if not current then return nil end
local ok, request = pcall(cjson.decode, current)
if not ok or type(request) ~= 'table' or type(request.revision) ~= 'number' then
  redis.call('DEL', KEYS[1])
  return nil
end
local revision = tonumber(ARGV[1])
if request.revision < revision then
  redis.call('DEL', KEYS[1])
  return nil
end
if request.revision ~= revision then return nil end
if type(request.requested_by) == 'string' and request.requested_by ~= ARGV[4] then
  return nil
end
local now = tonumber(ARGV[2])
if type(request.claimed_at) == 'number' and now - request.claimed_at < tonumber(ARGV[3]) then
  return nil
end
request.claimed_at = now
local encoded = cjson.encode(request)
redis.call('SET', KEYS[1], encoded, 'KEEPTTL')
return encoded
"""

# A report for revision R fulfils any request for R or earlier.
_FULFIL_SCRIPT = """
local current = redis.call('GET', KEYS[1])
if not current then return 0 end
local ok, request = pcall(cjson.decode, current)
if ok and type(request) == 'table' and type(request.revision) == 'number'
   and request.revision > tonumber(ARGV[1]) then
  return 0
end
redis.call('DEL', KEYS[1])
return 1
"""


def _key(workspace_id: uuid.UUID) -> str:
    return branch_mutable_key("lodge:app-workspace:preview-request", workspace_id)


def _decode(raw: Any) -> dict[str, Any] | None:
    """Only this module writes the slot, so a stored value is always one request."""

    return json.loads(raw) if raw else None


def record_preview_request(
    workspace_id: uuid.UUID,
    revision: int,
    *,
    requested_by: uuid.UUID | None,
    steps: list[dict[str, str]] | None = None,
) -> bool:
    """Record that the agent asked for ``revision`` to run, replacing any earlier ask.

    ``requested_by`` is the operator whose approval the run carries. Only that
    operator's browser may claim it, so approving a run never executes app code
    in a colleague's open tab under the colleague's identity.

    ``steps`` are what the browser does in the app before it reports.

    Returns False when the request could not be stored. The caller tells the
    agent so, because a request nobody can claim is the loop this prevents.
    """

    request = {
        "revision": revision,
        "requested_by": str(requested_by) if requested_by is not None else None,
        "requested_at": time.time(),
        "claimed_at": None,
        # Lua's JSON encoder turns an empty list into an object, so omit it.
        **({"steps": steps} if steps else {}),
    }
    try:
        redis_client.get_redis().set(
            _key(workspace_id), json.dumps(request), ex=REQUEST_TTL_SECONDS
        )
    except Exception:  # noqa: BLE001 - reported to the agent through the return value
        logger.warning("Could not record preview request for %s", workspace_id, exc_info=True)
        return False
    return True


def claim_preview_request(
    workspace_id: uuid.UUID, current_revision: int, *, claimant: uuid.UUID
) -> dict[str, Any] | None:
    """Claim the pending request for ``current_revision`` on ``claimant``'s behalf.

    Returns None when there is nothing this caller may run: no request, one for
    another revision, one claimed within its lease, or one another operator
    approved.
    """

    raw = redis_client.get_redis().eval(
        _CLAIM_SCRIPT,
        1,
        _key(workspace_id),
        str(current_revision),
        repr(time.time()),
        str(CLAIM_LEASE_SECONDS),
        str(claimant),
    )
    return _decode(raw)


def fulfil_preview_request(workspace_id: uuid.UUID, reported_revision: int) -> None:
    """Clear the pending request once a report for its revision (or later) is stored."""

    try:
        redis_client.get_redis().eval(_FULFIL_SCRIPT, 1, _key(workspace_id), str(reported_revision))
    except Exception:  # noqa: BLE001 - the request then expires on its own TTL
        logger.warning("Could not clear preview request for %s", workspace_id, exc_info=True)


def read_preview_request(workspace_id: uuid.UUID) -> dict[str, Any] | None:
    """Return the pending request, or None when there is none or it cannot be read."""

    try:
        raw = redis_client.get_redis().get(_key(workspace_id))
    except Exception:  # noqa: BLE001 - a missing cache reads as "no pending request"
        logger.warning("Could not read preview request for %s", workspace_id, exc_info=True)
        return None
    return _decode(raw)


def preview_request_state(request: dict[str, Any], *, now: float | None = None) -> str:
    """Classify a request as running_in_browser, waiting_for_browser, or no_browser_attached."""

    now = time.time() if now is None else now
    claimed_at = request.get("claimed_at")
    if isinstance(claimed_at, (int, float)):
        # A claim past its lease never reported: the claiming tab went away.
        return (
            "running_in_browser"
            if now - claimed_at < CLAIM_LEASE_SECONDS
            else "no_browser_attached"
        )
    requested_at = request.get("requested_at")
    if isinstance(requested_at, (int, float)) and now - requested_at < UNCLAIMED_GRACE_SECONDS:
        return "waiting_for_browser"
    return "no_browser_attached"


__all__ = [
    "CLAIM_LEASE_SECONDS",
    "REQUEST_TTL_SECONDS",
    "UNCLAIMED_GRACE_SECONDS",
    "claim_preview_request",
    "fulfil_preview_request",
    "preview_request_state",
    "read_preview_request",
    "record_preview_request",
]
