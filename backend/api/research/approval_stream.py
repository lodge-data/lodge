"""SSE heartbeat and approval delivery for agent runs."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from time import monotonic

from backend.core.agent import approvals
from backend.core.agent.events import AgentEvent

# Keep the established logger name so operational alerts and existing
# log-based checks do not change merely because the implementation moved.
logger = logging.getLogger("backend.api.research.stream")

_LISTENER_REFRESH_SECONDS = approvals.LISTENER_TTL_SECONDS / 3


async def with_heartbeat(
    source,
    *,
    interval: float,
    conversation_id: uuid.UUID | None = None,
):
    """Add heartbeats and approval events without detaching live work.

    The listener heartbeat runs while a tool is blocked on an approval,
    letting the waiter distinguish an operator who is thinking from a
    detached client. Prompts raised inside a running tool, such as sandbox
    egress approval, are polled from Redis because the blocked runner
    cannot yield them directly.
    """
    iterator = source.__aiter__()
    next_event = asyncio.ensure_future(iterator.__anext__())
    last_listener_mark = 0.0

    async def mark_listener() -> None:
        nonlocal last_listener_mark
        if conversation_id is None:
            return
        now = monotonic()
        if now - last_listener_mark < _LISTENER_REFRESH_SECONDS:
            return
        last_listener_mark = now
        try:
            await asyncio.to_thread(approvals.mark_listener, conversation_id)
        except Exception:
            # Redis is also the decision channel. The stream stays alive,
            # while the waiter abandons after its normal grace period.
            logger.debug("approval listener refresh failed", exc_info=True)

    announced: set[str] = set()
    resolved: set[str] = set()

    async def new_approval_events(*, announce_new: bool = True) -> list[AgentEvent]:
        if conversation_id is None:
            return []
        try:
            pending = await asyncio.to_thread(
                approvals.pending_for_conversation,
                conversation_id,
            )
        except Exception:
            logger.debug("approval poll failed", exc_info=True)
            return []

        pending_ids = {request.request_id for request in pending}
        fresh = (
            [request for request in pending if request.request_id not in announced]
            if announce_new
            else []
        )
        announced.update(request.request_id for request in fresh)
        events = [AgentEvent(type="approval_request", data=request.to_event()) for request in fresh]

        # A nested prompt can only report resolution through Redis because
        # its tool thread is blocked and cannot emit directly.
        for request_id in sorted(announced - pending_ids - resolved):
            resolved.add(request_id)
            events.append(
                AgentEvent(
                    type="approval_resolved",
                    data={
                        "request_id": request_id,
                        "decision": (approvals.settled_decision(request_id) or approvals.TIMEOUT),
                    },
                )
            )
        return events

    try:
        while True:
            await mark_listener()
            done, _ = await asyncio.wait({next_event}, timeout=interval)
            if not done:
                for approval_event in await new_approval_events():
                    yield approval_event
                yield AgentEvent(type="heartbeat", data={})
                continue
            try:
                event = next_event.result()
            except StopAsyncIteration:
                if announced - resolved:
                    for approval_event in await new_approval_events(announce_new=False):
                        yield approval_event
                return
            if event.type == "done" and announced - resolved:
                # The tool can settle a nested request and end between polls.
                # Send its resolution before the terminal event closes the UI.
                for approval_event in await new_approval_events(announce_new=False):
                    yield approval_event
            if event.type == "approval_request":
                request_id = (event.data or {}).get("request_id")
                if request_id:
                    # Direct runner prompts emit their own resolution.
                    announced.add(str(request_id))
                    resolved.add(str(request_id))
            yield event
            next_event = asyncio.ensure_future(iterator.__anext__())
    finally:
        # A stopped run must remain owned until its generator has genuinely
        # unwound. Detaching a cancellation-resistant tool here lets it keep
        # mutating after the UI says "Stopped" and admits a conflicting next
        # turn. Shell subprocesses are cancellable at their process boundary;
        # any other slow cleanup remains visibly "Stopping" instead of being
        # hidden in an untracked task.
        next_event.cancel()
        with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
            await next_event
        with contextlib.suppress(Exception):
            await iterator.aclose()
