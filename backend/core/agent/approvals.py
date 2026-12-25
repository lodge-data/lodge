"""Blocking operator approvals for a live agent run.

Lodge already has two operator channels and neither can carry a decision.
Steering (:mod:`backend.core.agent.steering`) is one-way: the operator
pushes, the loop drains. A blocker (:mod:`backend.core.agent.blockers`)
is a refusal the model surfaces and then moves past. Neither lets a tool
say "I need permission for this specific thing" and wait for an answer.

This module is that missing primitive: a request the agent parks, the UI
renders as a prompt, the operator answers, and the waiting tool resumes
with the decision. Sandbox network egress is the first caller -- reaching
a domain that is not already allowed raises a prompt naming the host and
why the agent wants it -- but nothing here is network-specific.

Two keys per request, mirroring the steering module's TTL discipline so a
crashed backend cannot strand a prompt:

- ``agent:approval:pending:{request_id}`` -- the request envelope, read by
  the API so a reconnecting client can re-render a prompt it missed.
- ``agent:approval:decision:{request_id}`` -- a one-element list the
  resolver pushes to. Waiters block on it, so an answer wakes the tool
  immediately instead of on a poll interval.

The wait is always bounded. An operator who walks away gets the agent a
``TIMEOUT`` decision it can report, never a run wedged until the worker
is killed.

Bounded was not enough on its own. The first version blocked for the
full ten minutes on a single ``blpop``, which is right only while a
client is actually watching. With nobody attached -- the operator closed
the tab, or the run is a test or a scheduled job with no SSE consumer --
the tool held a worker thread for ten minutes waiting for an answer to a
card that was never rendered. It froze the test suite outright.

So the wait also tracks whether anyone can answer. The stream keeps
``agent:approval:listener:{conversation_id}`` alive while a consumer is
attached, and the waiter polls in short slices instead of one long
block. Slices that find no listener accumulate; once the grace period
passes with nobody watching, the wait ends in ``ABANDONED``. A prompt
nobody can see is a refusal, and it should resolve in seconds rather
than minutes. Polling in slices also survives a reload: a client that
reconnects within the grace refreshes the key and the waiter keeps
waiting.
"""

from __future__ import annotations

import asyncio
import json
import math
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from time import monotonic as _monotonic
from typing import Any, Final, cast

import backend.core.clients.redis as redis_client
from backend.core.conversation_runtime import conversation_runtime_key

# Decisions a resolver may record. ``SESSION`` differs from ``ONCE`` only
# in what the caller does afterwards: this module records the operator's
# answer and never persists an allowlist itself, so a policy change does
# not have to reason about approvals that were already in flight.
APPROVE_ONCE: Final = "approve_once"
APPROVE_SESSION: Final = "approve_session"
DENY: Final = "deny"
TIMEOUT: Final = "timeout"
# No client was attached to answer. Distinct from TIMEOUT so the tool can
# tell the model "nobody was watching" rather than "you were too slow",
# and distinct from DENY so it is never mistaken for an operator's answer.
ABANDONED: Final = "abandoned"

# Only an operator can produce these; ABANDONED and TIMEOUT are outcomes
# this module synthesises, never decisions anyone records.
VALID_DECISIONS: Final = frozenset({APPROVE_ONCE, APPROVE_SESSION, DENY})

# How long a tool waits before giving up. Comfortably longer than an
# operator needs to read a prompt and click, and comfortably shorter than
# the steering run-active TTL (900s) so a timed-out approval never
# outlives the run that raised it.
DEFAULT_WAIT_SECONDS: Final = 600

# Pending envelopes outlive the wait slightly so a client reconnecting at
# the moment of expiry still sees why its prompt vanished.
_PENDING_TTL_SECONDS: Final = DEFAULT_WAIT_SECONDS + 60

# A decision pushed after the waiter gave up would otherwise sit in Redis
# forever. Short TTL: the only legitimate reader is a waiter that is still
# blocked, and it drains the list the moment the push lands.
_DECISION_TTL_SECONDS: Final = 60

# Length of one wait slice. Short enough that an unattended run gives up
# promptly, long enough that a watched run is still woken by the push
# rather than by the poll -- ``blpop`` returns the instant a decision
# lands, so this bounds the *give-up* latency, not the answer latency.
_POLL_SECONDS: Final = 5

# How long the listener key survives without a refresh. The stream
# refreshes on its keepalive cadence, so this only has to outlast one
# keepalive plus jitter.
LISTENER_TTL_SECONDS: Final = 30

# How long to keep waiting with nobody attached. Covers a page reload or
# a brief disconnect without stranding the tool: a client that comes back
# inside this window refreshes the key and the wait continues.
_ABANDONED_GRACE_SECONDS: Final = 30


@dataclass(frozen=True)
class ApprovalRequest:
    """An outstanding request for operator permission.

    Carries the whole rendered prompt, not just an id and a reason. A
    client that reloads mid-prompt rebuilds the card from this envelope,
    and a card missing its details would ask the operator to approve a
    change they can no longer see -- the exact failure the preview exists
    to prevent.
    """

    request_id: str
    conversation_id: str
    kind: str
    subject: str
    reason: str
    created_at: str
    tool: str = ""
    details: list[dict[str, str]] = field(default_factory=list)
    reversible: bool = True

    def to_event(self) -> dict[str, Any]:
        """Projection streamed to the client as an ``approval_request``."""
        return asdict(self)


@dataclass(frozen=True)
class ApprovalOutcome:
    decision: str
    decided_by: str | None = None

    @property
    def approved(self) -> bool:
        return self.decision in {APPROVE_ONCE, APPROVE_SESSION}

    @property
    def remember(self) -> bool:
        """Whether the caller should stop asking for this subject."""
        return self.decision == APPROVE_SESSION


class UnknownApprovalError(Exception):
    """Raised when resolving a request that is not pending."""


def create_request(
    conversation_id: uuid.UUID,
    *,
    kind: str,
    subject: str,
    reason: str,
    tool: str = "",
    details: list[dict[str, str]] | None = None,
    reversible: bool = True,
) -> ApprovalRequest:
    """Park a request and return it so the caller can stream the prompt."""
    request = ApprovalRequest(
        request_id=uuid.uuid4().hex,
        conversation_id=str(conversation_id),
        kind=kind,
        subject=subject,
        reason=reason,
        created_at=datetime.now(timezone.utc).isoformat(),
        tool=tool,
        details=list(details or []),
        reversible=reversible,
    )
    client = redis_client.get_redis()
    pipe = client.pipeline()
    pipe.set(_pending_key(request.request_id), json.dumps(asdict(request)))
    pipe.expire(_pending_key(request.request_id), _PENDING_TTL_SECONDS)
    pipe.sadd(_conversation_key(conversation_id), request.request_id)
    pipe.expire(_conversation_key(conversation_id), _PENDING_TTL_SECONDS)
    pipe.execute()
    return request


async def await_decision(
    request: ApprovalRequest,
    *,
    wait_seconds: int = DEFAULT_WAIT_SECONDS,
) -> ApprovalOutcome:
    """Block until the request is resolved, abandoned, or timed out.

    Runs the blocking pop on a worker thread: the redis client is
    synchronous, and blocking the event loop here would stall every other
    conversation on this worker, not just this one.

    Waits in slices rather than one long block so the loop can notice
    that nothing is listening. A single ``blpop(wait_seconds)`` cannot:
    it commits the thread for the whole timeout no matter what happens on
    the other side.
    """
    client = redis_client.get_redis()
    key = _decision_key(request.request_id)
    conversation_id = request.conversation_id
    deadline = _monotonic() + wait_seconds
    unwatched_since: float | None = None
    popped = None
    try:
        while True:
            remaining = deadline - _monotonic()
            if remaining <= 0:
                break
            slice_seconds = min(_POLL_SECONDS, max(1, math.ceil(remaining)))
            popped = await asyncio.to_thread(client.blpop, [key], slice_seconds)
            if popped:
                break

            now = _monotonic()
            if _has_listener(conversation_id):
                # A reconnect inside the grace window resets the clock.
                unwatched_since = None
                continue
            if unwatched_since is None:
                unwatched_since = now
            elif now - unwatched_since >= _ABANDONED_GRACE_SECONDS:
                return ApprovalOutcome(decision=ABANDONED)
    except asyncio.CancelledError:
        _discard(request)
        raise
    finally:
        # The prompt is answered, abandoned, or expired; either way it
        # must stop being advertised to reconnecting clients.
        _discard(request)

    return _outcome_from_popped(popped)


def _outcome_from_popped(popped) -> ApprovalOutcome:
    """Interpret a blpop result. A malformed payload denies rather than
    approves: an answer nobody can read must never widen access."""
    if not popped:
        return ApprovalOutcome(decision=TIMEOUT)
    _, raw = popped
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return ApprovalOutcome(decision=DENY)
    decision = payload.get("decision")
    if decision not in VALID_DECISIONS:
        return ApprovalOutcome(decision=DENY)
    return ApprovalOutcome(decision=decision, decided_by=payload.get("decided_by"))


def wait_for_decision_blocking(
    request: ApprovalRequest,
    *,
    wait_seconds: int = DEFAULT_WAIT_SECONDS,
    cancel_requested: Callable[[], bool] | None = None,
) -> ApprovalOutcome:
    """Synchronous twin of :func:`await_decision`, same abandon semantics.

    The egress broker serves sandbox requests from a plain thread, not an
    event loop. Wrapping the async version in ``asyncio.run`` would work
    but is a loop per request; running the async one via ``to_thread``
    from here would make the wait uncancellable. The loop is short enough
    to state twice, and both share the listener check, the discard, and
    the payload interpretation.
    """
    client = redis_client.get_redis()
    key = _decision_key(request.request_id)
    deadline = _monotonic() + wait_seconds
    unwatched_since: float | None = None
    popped = None
    try:
        while True:
            if cancel_requested is not None and cancel_requested():
                return ApprovalOutcome(decision=ABANDONED)
            remaining = deadline - _monotonic()
            if remaining <= 0:
                break
            poll_seconds = 1 if cancel_requested is not None else _POLL_SECONDS
            slice_seconds = min(poll_seconds, max(1, math.ceil(remaining)))
            popped = client.blpop([key], slice_seconds)
            if popped:
                break
            now = _monotonic()
            if _has_listener(request.conversation_id):
                unwatched_since = None
                continue
            if unwatched_since is None:
                unwatched_since = now
            elif now - unwatched_since >= _ABANDONED_GRACE_SECONDS:
                return ApprovalOutcome(decision=ABANDONED)
    finally:
        _discard(request)
    return _outcome_from_popped(popped)


def resolve(
    request_id: str,
    *,
    decision: str,
    decided_by: str | None = None,
) -> None:
    """Record the operator's answer and wake the waiting tool."""
    if decision not in VALID_DECISIONS:
        raise ValueError(f"Unknown approval decision: {decision!r}")
    client = redis_client.get_redis()
    if not client.exists(_pending_key(request_id)):
        raise UnknownApprovalError(request_id)
    payload = json.dumps({"decision": decision, "decided_by": decided_by})
    pipe = client.pipeline()
    pipe.rpush(_decision_key(request_id), payload)
    pipe.expire(_decision_key(request_id), _DECISION_TTL_SECONDS)
    # Also recorded flat, for the stream. A prompt raised inside a
    # running tool is answered by the waiting thread, which has no way to
    # yield an ``approval_resolved`` event; the stream reads this to
    # settle the card instead of leaving it spinning forever.
    pipe.setex(_outcome_key(request_id), _DECISION_TTL_SECONDS, decision)
    pipe.execute()


def settled_decision(request_id: str) -> str | None:
    """The recorded answer for a request, if it has been answered."""
    try:
        raw = redis_client.get_redis().get(_outcome_key(request_id))
    except Exception:
        return None
    if raw is None:
        return None
    return raw.decode() if isinstance(raw, bytes) else str(raw)


def pending_for_conversation(conversation_id: uuid.UUID) -> list[ApprovalRequest]:
    """Requests still awaiting an answer, for a reconnecting client.

    Ids whose envelope has expired are swept from the index rather than
    returned, so a stale set cannot resurrect a dead prompt.
    """
    client = redis_client.get_redis()
    index_key = _conversation_key(conversation_id)
    out: list[ApprovalRequest] = []
    stale: list[str] = []
    raw_ids = cast(set[Any], client.smembers(index_key) or set())
    for raw_id in raw_ids:
        request_id = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
        envelope = client.get(_pending_key(request_id))
        if envelope is None:
            stale.append(request_id)
            continue
        try:
            serialized = cast(str | bytes | bytearray, envelope)
            out.append(ApprovalRequest(**json.loads(serialized)))
        except (TypeError, ValueError):
            stale.append(request_id)
    if stale:
        client.srem(index_key, *stale)
    return sorted(out, key=lambda request: request.created_at)


def clear_conversation(conversation_id: uuid.UUID) -> None:
    """Drop every prompt for a conversation when its run ends.

    Without this, a run killed mid-prompt would leave the operator
    looking at an approval whose waiter no longer exists.
    """
    client = redis_client.get_redis()
    index_key = _conversation_key(conversation_id)
    raw_ids = cast(set[Any], client.smembers(index_key) or set())
    for raw_id in raw_ids:
        request_id = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
        client.delete(_pending_key(request_id), _decision_key(request_id))
    client.delete(index_key)


def _discard(request: ApprovalRequest) -> None:
    client = redis_client.get_redis()
    pipe = client.pipeline()
    pipe.delete(_pending_key(request.request_id))
    pipe.srem(_conversation_key(uuid.UUID(request.conversation_id)), request.request_id)
    pipe.execute()


def _pending_key(request_id: str) -> str:
    return conversation_runtime_key("agent:approval:pending", request_id)


def _decision_key(request_id: str) -> str:
    return conversation_runtime_key("agent:approval:decision", request_id)


def _conversation_key(conversation_id: uuid.UUID) -> str:
    return conversation_runtime_key("agent:approval:conversation", conversation_id)


def _outcome_key(request_id: str) -> str:
    return conversation_runtime_key("agent:approval:outcome", request_id)


def _listener_key(conversation_id: str) -> str:
    return conversation_runtime_key("agent:approval:listener", conversation_id)


def mark_listener(conversation_id: uuid.UUID) -> None:
    """Record that a client is attached and can answer prompts.

    Called by the stream on every keepalive. The key is a short-lived
    heartbeat rather than a set-on-connect / clear-on-disconnect flag
    because a client that dies without unsubscribing would otherwise look
    attached forever, which is the exact failure this guards against.
    """
    redis_client.get_redis().setex(_listener_key(str(conversation_id)), LISTENER_TTL_SECONDS, "1")


def clear_listener(conversation_id: uuid.UUID) -> None:
    """Drop the heartbeat when a stream detaches cleanly."""
    redis_client.get_redis().delete(_listener_key(str(conversation_id)))


def _has_listener(conversation_id: str) -> bool:
    """Whether a client could render and answer a prompt right now.

    Redis is also the decision channel, so a failed listener check means
    the operator cannot answer through this path. Treat it as detached
    and abandon after the normal grace period instead of occupying a
    worker for the full approval timeout.
    """
    try:
        return bool(redis_client.get_redis().exists(_listener_key(conversation_id)))
    except Exception:
        return False
