"""Blocking operator approvals.

The contract these protect: a waiting tool always gets an answer, the
prompt stops being advertised the moment it is settled, and a run that
dies mid-prompt does not strand the operator looking at a question
nobody is listening for.
"""

import asyncio
import uuid

import pytest

from backend.core.agent import approvals


@pytest.fixture
def conversation_id() -> uuid.UUID:
    return uuid.uuid4()


def _make(conversation_id: uuid.UUID, subject: str = "brownbears.com"):
    return approvals.create_request(
        conversation_id,
        kind="network_domain",
        subject=subject,
        reason="fetch women's rowing roster",
    )


def test_created_request_is_pending(redis_client, conversation_id) -> None:
    request = _make(conversation_id)
    pending = approvals.pending_for_conversation(conversation_id)
    assert [p.request_id for p in pending] == [request.request_id]
    assert pending[0].subject == "brownbears.com"
    assert pending[0].reason == "fetch women's rowing roster"


async def test_approval_wakes_the_waiter(redis_client, conversation_id) -> None:
    request = _make(conversation_id)

    async def answer() -> None:
        # Yield so the waiter is genuinely blocked before the answer lands.
        await asyncio.sleep(0.05)
        approvals.resolve(request.request_id, decision=approvals.APPROVE_ONCE, decided_by="mark")

    outcome, _ = await asyncio.gather(approvals.await_decision(request, wait_seconds=5), answer())
    assert outcome.approved is True
    assert outcome.remember is False
    assert outcome.decided_by == "mark"


async def test_session_approval_asks_caller_to_remember(redis_client, conversation_id) -> None:
    request = _make(conversation_id)

    async def answer() -> None:
        await asyncio.sleep(0.05)
        approvals.resolve(request.request_id, decision=approvals.APPROVE_SESSION)

    outcome, _ = await asyncio.gather(approvals.await_decision(request, wait_seconds=5), answer())
    assert outcome.approved is True
    assert outcome.remember is True


async def test_denial_is_not_approval(redis_client, conversation_id) -> None:
    request = _make(conversation_id)

    async def answer() -> None:
        await asyncio.sleep(0.05)
        approvals.resolve(request.request_id, decision=approvals.DENY)

    outcome, _ = await asyncio.gather(approvals.await_decision(request, wait_seconds=5), answer())
    assert outcome.approved is False
    assert outcome.decision == approvals.DENY


async def test_unanswered_request_times_out_instead_of_hanging(
    redis_client, conversation_id
) -> None:
    request = _make(conversation_id)
    outcome = await approvals.await_decision(request, wait_seconds=1)
    assert outcome.decision == approvals.TIMEOUT
    assert outcome.approved is False


async def test_settled_request_stops_being_advertised(redis_client, conversation_id) -> None:
    request = _make(conversation_id)

    async def answer() -> None:
        await asyncio.sleep(0.05)
        approvals.resolve(request.request_id, decision=approvals.APPROVE_ONCE)

    await asyncio.gather(approvals.await_decision(request, wait_seconds=5), answer())
    assert approvals.pending_for_conversation(conversation_id) == []


async def test_timed_out_request_stops_being_advertised(redis_client, conversation_id) -> None:
    request = _make(conversation_id)
    await approvals.await_decision(request, wait_seconds=1)
    assert approvals.pending_for_conversation(conversation_id) == []


def test_resolving_an_unknown_request_raises(redis_client) -> None:
    with pytest.raises(approvals.UnknownApprovalError):
        approvals.resolve(uuid.uuid4().hex, decision=approvals.APPROVE_ONCE)


def test_invalid_decision_is_rejected(redis_client, conversation_id) -> None:
    request = _make(conversation_id)
    with pytest.raises(ValueError):
        approvals.resolve(request.request_id, decision="maybe")


def test_clear_conversation_drops_every_prompt(redis_client, conversation_id) -> None:
    _make(conversation_id, subject="a.example")
    _make(conversation_id, subject="b.example")
    assert len(approvals.pending_for_conversation(conversation_id)) == 2

    approvals.clear_conversation(conversation_id)
    assert approvals.pending_for_conversation(conversation_id) == []


def test_pending_is_scoped_to_its_conversation(redis_client) -> None:
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    _make(mine, subject="mine.example")
    _make(theirs, subject="theirs.example")

    assert [p.subject for p in approvals.pending_for_conversation(mine)] == ["mine.example"]
    assert [p.subject for p in approvals.pending_for_conversation(theirs)] == ["theirs.example"]


def test_pending_sweeps_ids_whose_envelope_expired(redis_client, conversation_id) -> None:
    request = _make(conversation_id)
    # Simulate TTL expiry of the envelope while the index still lists it.
    redis_client.delete(approvals._pending_key(request.request_id))
    assert approvals.pending_for_conversation(conversation_id) == []
    assert redis_client.smembers(approvals._conversation_key(conversation_id)) == set()


async def test_cancelled_wait_releases_the_prompt(redis_client, conversation_id) -> None:
    # A run killed mid-prompt must not leave the operator staring at a
    # question whose waiter is gone.
    request = _make(conversation_id)
    task = asyncio.create_task(approvals.await_decision(request, wait_seconds=30))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert approvals.pending_for_conversation(conversation_id) == []


def test_pending_envelope_carries_the_whole_card(redis_client, conversation_id) -> None:
    """A reconnecting client must rebuild the full prompt, not a stub.

    Serving only a reason would put the operator in front of a card
    asking them to approve a change whose details they cannot see, which
    is precisely what the preview exists to prevent.
    """
    approvals.create_request(
        conversation_id,
        kind="table_write",
        subject="datatable:rowing_2024",
        reason="Create DataTable 'rowing_2024' from a SQL query",
        tool="exec_project_sql",
        details=[{"label": "statement", "value": "SELECT a FROM rosters"}],
        reversible=False,
    )
    (restored,) = approvals.pending_for_conversation(conversation_id)

    assert restored.tool == "exec_project_sql"
    assert restored.details == [{"label": "statement", "value": "SELECT a FROM rosters"}]
    assert restored.reversible is False


# --- nobody is listening ------------------------------------------------


async def test_unwatched_wait_abandons_instead_of_holding_a_worker(
    redis_client, conversation_id, monkeypatch
) -> None:
    """The regression: a single 600s blpop held a worker thread waiting
    for an answer to a card no client had rendered. It froze the whole
    test suite, and in production it stalled any run whose operator had
    closed the tab."""
    monkeypatch.setattr(approvals, "_ABANDONED_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(approvals, "_POLL_SECONDS", 0.01)
    request = _make(conversation_id)

    outcome = await asyncio.wait_for(approvals.await_decision(request, wait_seconds=30), timeout=5)

    assert outcome.decision == approvals.ABANDONED
    assert outcome.approved is False


async def test_a_watched_wait_is_not_abandoned(redis_client, conversation_id, monkeypatch) -> None:
    monkeypatch.setattr(approvals, "_ABANDONED_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(approvals, "_POLL_SECONDS", 0.01)
    approvals.mark_listener(conversation_id)
    request = _make(conversation_id)

    async def answer() -> None:
        await asyncio.sleep(0.2)
        approvals.resolve(request.request_id, decision=approvals.APPROVE_ONCE)

    outcome, _ = await asyncio.gather(approvals.await_decision(request, wait_seconds=30), answer())
    # Attached the whole time, so the grace window never starts even
    # though it is far shorter than the operator took to answer.
    assert outcome.approved is True


async def test_reconnect_inside_the_grace_keeps_the_prompt_alive(
    redis_client, conversation_id, monkeypatch
) -> None:
    monkeypatch.setattr(approvals, "_ABANDONED_GRACE_SECONDS", 0.3)
    monkeypatch.setattr(approvals, "_POLL_SECONDS", 0.01)
    request = _make(conversation_id)

    async def reconnect_then_answer() -> None:
        # Detached at first, back before the grace expires -- a reload.
        await asyncio.sleep(0.1)
        approvals.mark_listener(conversation_id)
        await asyncio.sleep(0.4)
        approvals.resolve(request.request_id, decision=approvals.APPROVE_ONCE)

    outcome, _ = await asyncio.gather(
        approvals.await_decision(request, wait_seconds=30), reconnect_then_answer()
    )
    assert outcome.approved is True


def test_listener_mark_expires_rather_than_latching(redis_client, conversation_id) -> None:
    # A heartbeat, not a flag: a client that dies without unsubscribing
    # must stop counting as attached on its own.
    approvals.mark_listener(conversation_id)
    assert approvals._has_listener(str(conversation_id)) is True
    ttl = redis_client.ttl(approvals._listener_key(str(conversation_id)))
    assert 0 < ttl <= approvals.LISTENER_TTL_SECONDS

    approvals.clear_listener(conversation_id)
    assert approvals._has_listener(str(conversation_id)) is False


def test_listener_check_fails_detached_when_redis_is_unavailable(
    conversation_id, monkeypatch
) -> None:
    def unavailable():
        raise ConnectionError("redis unavailable")

    monkeypatch.setattr(approvals.redis_client, "get_redis", unavailable)

    assert approvals._has_listener(str(conversation_id)) is False


def test_abandoned_is_not_a_recordable_decision() -> None:
    # Only an operator produces a decision; ABANDONED and TIMEOUT are
    # synthesised, and must never be mistakable for an answer.
    assert approvals.ABANDONED not in approvals.VALID_DECISIONS
    assert approvals.TIMEOUT not in approvals.VALID_DECISIONS


def test_long_multiline_approval_details_survive_pending_round_trip(
    redis_client, conversation_id
) -> None:
    from backend.core.agent.tool_previews import control_preview

    patch = "*** Begin Patch\n" + "  unchanged context\n" * 300 + "*** End Patch\n"
    preview = control_preview(
        {"action": "apply_patch", "workspace_id": "app", "patch": patch},
        workspace_kind="app_workspace",
        mutation_kind="asset_state",
    )
    assert preview is not None
    request = approvals.create_request(
        conversation_id,
        kind="asset_state",
        subject=preview.subject,
        reason=preview.summary,
        details=[{"label": key, "value": value} for key, value in preview.details],
    )
    (restored,) = approvals.pending_for_conversation(conversation_id)
    assert restored.request_id == request.request_id
    assert {detail["label"]: detail["value"] for detail in restored.details}["patch"] == patch
