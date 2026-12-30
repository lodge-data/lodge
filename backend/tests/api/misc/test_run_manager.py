"""Cross-worker detached runs over Redis Streams.

Pins the decoupling contract — the run task buffers events to Redis and
runs to completion whether or not a viewer is attached, a viewer (from
any worker) replays the stream then tails to the terminal marker, the
atomic SET-NX guard rejects a concurrent start, and the per-user cap
holds. A separate RunManager instance stands in for a second worker
sharing the same (fake) Redis.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest

import backend.api.research.run_manager as rm
from backend.api.research.run_manager import (
    RunAlreadyActiveError,
    RunLimitExceededError,
    RunManager,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def fake_run_redis(monkeypatch):
    """Patch the run-manager's async Redis with fakeredis backed by a
    shared FakeServer. Each ``get_redis()`` returns a fresh client on the
    same server, modelling separate uvicorn workers with independent
    connections to one Redis — the real cross-worker topology."""
    import fakeredis
    import fakeredis.aioredis

    server = fakeredis.FakeServer()

    async def _get_redis():
        return fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)

    monkeypatch.setattr(rm, "get_redis", _get_redis)
    monkeypatch.setattr(rm, "_renewal_redis", lambda: fakeredis.FakeRedis(server=server))
    return server


async def _drain(manager: RunManager, conversation_id: uuid.UUID) -> list[str]:
    return [event async for event in manager.viewer(conversation_id)]


async def test_run_completes_without_any_viewer(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()
    persisted: list[str] = []

    async def session(publish) -> None:
        publish("event: a\ndata: {}\n\n")
        publish("event: b\ndata: {}\n\n")
        persisted.append("saved")

    await manager.start(conversation_id, session)
    await asyncio.gather(*manager._tasks)

    assert persisted == ["saved"]
    assert await manager.is_active(conversation_id) is False
    collected = await _drain(manager, conversation_id)
    # The run never published ``done``, so the viewer closes it with one.
    assert [e.split("\n")[0] for e in collected] == ["event: a", "event: b", "event: done"]


async def test_viewer_keeps_the_run_s_own_closing_done(fake_run_redis) -> None:
    """A run's own ``done`` (which may carry checkpoint state the client acts
    on) is not followed by a second, bare one, even though persistence events
    such as ``assistant_message`` come after it."""
    manager = RunManager()
    conversation_id = uuid.uuid4()
    closing = 'event: done\ndata: {"checkpointed": true}\n\n'
    saved = 'event: assistant_message\ndata: {"id": "m1"}\n\n'

    async def session(publish) -> None:
        publish("event: a\ndata: {}\n\n")
        publish(closing)
        publish(saved)

    await manager.start(conversation_id, session)
    await asyncio.gather(*manager._tasks)

    assert await _drain(manager, conversation_id) == [
        "event: a\ndata: {}\n\n",
        closing,
        saved,
    ]


async def test_post_release_handoff_can_start_successor_run(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()
    sequence: list[str] = []
    successor_finished = asyncio.Event()

    async def successor(publish) -> None:
        sequence.append("successor")
        successor_finished.set()

    async def handoff() -> None:
        assert await manager.is_active(conversation_id) is False
        sequence.append("released")
        await manager.start(conversation_id, successor)

    async def first(publish) -> None:
        sequence.append("first")

    await manager.start(conversation_id, first, on_released=handoff)
    await asyncio.wait_for(successor_finished.wait(), timeout=5)
    while manager._tasks:
        await asyncio.gather(*tuple(manager._tasks))

    assert sequence == ["first", "released", "successor"]
    assert await manager.is_active(conversation_id) is False


async def test_viewer_disconnect_does_not_cancel_the_run(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()
    release = asyncio.Event()
    persisted: list[str] = []

    async def session(publish) -> None:
        publish("event: first\ndata: {}\n\n")
        await release.wait()
        publish("event: second\ndata: {}\n\n")
        persisted.append("saved")

    await manager.start(conversation_id, session)

    # Attach a viewer, read the first event, then abandon it (reload).
    viewer = manager.viewer(conversation_id)
    await asyncio.sleep(0.05)
    first = await viewer.__anext__()
    assert "first" in first
    await viewer.aclose()

    release.set()
    await asyncio.gather(*manager._tasks)
    assert persisted == ["saved"]


async def test_second_worker_can_reattach_and_tail(fake_run_redis) -> None:
    # Worker A starts the run; worker B (a distinct manager on the same
    # Redis) attaches and must see the whole stream.
    worker_a = RunManager()
    worker_b = RunManager()
    conversation_id = uuid.uuid4()
    release = asyncio.Event()

    async def session(publish) -> None:
        publish("event: e0\ndata: {}\n\n")
        publish("event: e1\ndata: {}\n\n")
        await release.wait()
        publish("event: e2\ndata: {}\n\n")

    await worker_a.start(conversation_id, session)
    await asyncio.sleep(0.05)  # let e0,e1 reach Redis

    collected: list[str] = []

    async def consume() -> None:
        async for event in worker_b.viewer(conversation_id):
            collected.append(event)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0.1)
    release.set()
    await asyncio.gather(*worker_a._tasks)
    await asyncio.wait_for(consumer, timeout=5)

    assert [e.split("\n")[0] for e in collected] == [
        "event: e0",
        "event: e1",
        "event: e2",
        "event: done",
    ]


async def test_concurrent_start_rejected_across_workers(fake_run_redis) -> None:
    worker_a = RunManager()
    worker_b = RunManager()
    conversation_id = uuid.uuid4()
    release = asyncio.Event()

    async def session(publish) -> None:
        await release.wait()

    await worker_a.start(conversation_id, session)
    # A second worker sharing the same Redis cannot start a duplicate.
    with pytest.raises(RunAlreadyActiveError):
        await worker_b.start(conversation_id, session)

    assert await worker_b.is_active(conversation_id) is True
    release.set()
    await asyncio.gather(*worker_a._tasks)
    assert await worker_a.is_active(conversation_id) is False


async def test_per_user_run_limit_is_enforced(fake_run_redis) -> None:
    manager = RunManager()
    user_id = uuid.uuid4()
    release = asyncio.Event()

    async def session(publish) -> None:
        await release.wait()

    for _ in range(rm._MAX_RUNS_PER_USER):
        await manager.start(uuid.uuid4(), session, user_id=user_id)

    with pytest.raises(RunLimitExceededError):
        await manager.start(uuid.uuid4(), session, user_id=user_id)

    # A different user is unaffected.
    await manager.start(uuid.uuid4(), session, user_id=uuid.uuid4())

    release.set()
    await asyncio.gather(*manager._tasks)


async def test_chats_whose_process_died_do_not_count_toward_the_limit(fake_run_redis) -> None:
    manager = RunManager()
    user_id = uuid.uuid4()
    client = await rm.get_redis()
    for _ in range(rm._MAX_RUNS_PER_USER):
        await client.sadd(rm._user_key(user_id), str(uuid.uuid4()))

    assert await manager.user_at_run_limit(user_id) is False
    assert await client.scard(rm._user_key(user_id)) == 0


async def test_finished_run_replays_then_attach_sees_inactive(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()

    async def session(publish) -> None:
        publish("event: only\ndata: {}\n\n")

    await manager.start(conversation_id, session)
    await asyncio.gather(*manager._tasks)

    # Within the completed-TTL window the stream still replays in full,
    # but is_active is false so /attach would 404 and the client falls
    # back to the persisted transcript.
    collected = await _drain(manager, conversation_id)
    assert [e.split("\n")[0] for e in collected] == ["event: only", "event: done"]
    assert await manager.is_active(conversation_id) is False


async def test_stream_is_length_capped(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()
    monkeypatch_len = rm._STREAM_MAXLEN

    async def session(publish) -> None:
        for i in range(monkeypatch_len + 200):
            publish(f"event: e{i}\ndata: {{}}\n\n")

    await manager.start(conversation_id, session)
    await asyncio.gather(*manager._tasks)

    client = await rm.get_redis()
    length = await client.xlen(rm._stream_key(conversation_id))
    # Bounded (approximate trim leaves a little slack), not all 20_200.
    assert length <= monkeypatch_len + 200
    assert length < monkeypatch_len + 500


async def test_cancel_stops_a_running_run_and_persists(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()
    cancel_event = asyncio.Event()
    persisted: list[str] = []

    async def session(publish) -> None:
        # Mirror run_session: stream, loop until cancelled, persist in finally.
        try:
            publish("event: a\ndata: {}\n\n")
            while not cancel_event.is_set():
                await asyncio.sleep(0.01)
        finally:
            persisted.append("saved")

    await manager.start(conversation_id, session, cancel_event=cancel_event)
    await asyncio.sleep(0.05)
    assert await manager.is_active(conversation_id) is True

    cancelled = await manager.cancel(conversation_id)
    assert cancelled is True
    await asyncio.wait_for(asyncio.gather(*manager._tasks), timeout=5)

    # Partial work persisted, active flag cleared so a new turn can start,
    # and the cancel flag did not leak.
    assert persisted == ["saved"]
    assert await manager.is_active(conversation_id) is False
    client = await rm.get_redis()
    assert await client.exists(rm._cancel_key(conversation_id)) == 0


async def test_cancel_is_cross_worker(fake_run_redis) -> None:
    # Worker A runs the turn; worker B (a distinct manager on the same Redis)
    # issues the stop. A's watcher sees the Redis flag and stops its task.
    worker_a = RunManager()
    worker_b = RunManager()
    conversation_id = uuid.uuid4()
    cancel_event = asyncio.Event()

    async def session(publish) -> None:
        while not cancel_event.is_set():
            await asyncio.sleep(0.01)

    await worker_a.start(conversation_id, session, cancel_event=cancel_event)
    await asyncio.sleep(0.05)

    cancelled = await worker_b.cancel(conversation_id)
    assert cancelled is True
    await asyncio.wait_for(asyncio.gather(*worker_a._tasks), timeout=5)
    assert await worker_a.is_active(conversation_id) is False


async def test_cross_worker_cancel_recovers_after_redis_poll_failure(
    fake_run_redis, monkeypatch
) -> None:
    worker_a = RunManager()
    worker_b = RunManager()
    conversation_id = uuid.uuid4()
    cancel_event = asyncio.Event()
    client = await rm.get_redis()
    original_exists = client.exists
    failed_once = False

    async def flaky_exists(key):
        nonlocal failed_once
        if key == rm._cancel_key(conversation_id) and not failed_once:
            failed_once = True
            raise ConnectionError("transient Redis failure")
        return await original_exists(key)

    async def same_client():
        return client

    monkeypatch.setattr(client, "exists", flaky_exists)
    monkeypatch.setattr(rm, "get_redis", same_client)

    async def session(publish) -> None:
        while not cancel_event.is_set():
            await asyncio.sleep(0.01)

    await worker_a.start(conversation_id, session, cancel_event=cancel_event)
    await asyncio.sleep(0.05)
    assert failed_once is True

    assert await worker_b.cancel(conversation_id) is True
    await asyncio.wait_for(asyncio.gather(*worker_a._tasks), timeout=5)
    assert await worker_a.is_active(conversation_id) is False


async def test_active_heartbeat_does_not_depend_on_stream_events(
    fake_run_redis, monkeypatch
) -> None:
    monkeypatch.setattr(rm, "_HEARTBEAT_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(rm, "_HEARTBEAT_TTL_SECONDS", 2)
    manager = RunManager()
    conversation_id = uuid.uuid4()
    release = asyncio.Event()

    async def silent_session(publish) -> None:
        await release.wait()

    await manager.start(conversation_id, silent_session)
    client = await rm.get_redis()
    await asyncio.sleep(1.25)
    first_ttl = await client.ttl(rm._active_key(conversation_id))
    await asyncio.sleep(1.0)
    second_ttl = await client.ttl(rm._active_key(conversation_id))

    assert first_ttl > 0
    assert second_ttl > 0
    assert await manager.is_active(conversation_id) is True

    release.set()
    await asyncio.gather(*manager._tasks)


async def test_a_busy_event_loop_does_not_let_a_second_turn_in(fake_run_redis, monkeypatch) -> None:
    """The turn's own loop held for longer than the claim lasts."""
    monkeypatch.setattr(rm, "_HEARTBEAT_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(rm, "_HEARTBEAT_TTL_SECONDS", 1)
    worker_a, worker_b = RunManager(), RunManager()
    conversation_id = uuid.uuid4()
    release = asyncio.Event()

    async def session(publish) -> None:
        await asyncio.sleep(0.05)
        time.sleep(1.6)  # noqa: ASYNC251 - blocking the loop is the case under test
        await release.wait()

    await worker_a.start(conversation_id, session)
    await asyncio.sleep(0.2)
    with pytest.raises(RunAlreadyActiveError):
        await worker_b.start(conversation_id, session)
    release.set()
    await asyncio.gather(*worker_a._tasks)
    assert await worker_a.is_active(conversation_id) is False


async def test_a_lapsed_claim_is_taken_back(fake_run_redis, monkeypatch) -> None:
    monkeypatch.setattr(rm, "_HEARTBEAT_INTERVAL_SECONDS", 0.05)
    manager = RunManager()
    conversation_id = uuid.uuid4()
    release = asyncio.Event()

    async def session(publish) -> None:
        await release.wait()

    await manager.start(conversation_id, session)
    client = await rm.get_redis()
    await client.delete(rm._active_key(conversation_id))
    await asyncio.sleep(0.4)
    assert await manager.is_active(conversation_id) is True
    release.set()
    await asyncio.gather(*manager._tasks)
    assert await manager.is_active(conversation_id) is False


async def test_a_turn_that_lost_its_chat_stops_and_leaves_the_other_one(
    fake_run_redis, monkeypatch
) -> None:
    monkeypatch.setattr(rm, "_HEARTBEAT_INTERVAL_SECONDS", 0.05)
    manager = RunManager()
    conversation_id = uuid.uuid4()
    finished: list[str] = []
    handed_over: list[str] = []

    async def session(publish) -> None:
        await asyncio.sleep(30)
        finished.append("ran on")

    async def on_released() -> None:
        handed_over.append("successor started")

    await manager.start(conversation_id, session, on_released=on_released)
    client = await rm.get_redis()
    await client.set(rm._active_key(conversation_id), "host=other turn=other", ex=60)
    await asyncio.wait_for(asyncio.gather(*manager._tasks), timeout=5)

    assert finished == [] and handed_over == []
    assert await client.get(rm._active_key(conversation_id)) == "host=other turn=other"


async def test_streams_and_flags_carry_ttls_no_leak(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()
    release = asyncio.Event()

    async def session(publish) -> None:
        publish("event: e0\ndata: {}\n\n")
        await release.wait()

    await manager.start(conversation_id, session)
    await asyncio.sleep(0.05)  # let the first event publish + refresh TTLs
    client = await rm.get_redis()

    # While running: active flag and stream both carry the heartbeat TTL,
    # so a SIGKILL'd worker's keys expire instead of leaking forever.
    active_ttl = await client.ttl(rm._active_key(conversation_id))
    stream_ttl = await client.ttl(rm._stream_key(conversation_id))
    assert 0 < active_ttl <= rm._HEARTBEAT_TTL_SECONDS
    assert 0 < stream_ttl <= rm._HEARTBEAT_TTL_SECONDS

    release.set()
    await asyncio.gather(*manager._tasks)

    # After a clean finish: active flag gone, stream kept on the shorter
    # completed-replay TTL (never persists indefinitely).
    assert await client.exists(rm._active_key(conversation_id)) == 0
    final_stream_ttl = await client.ttl(rm._stream_key(conversation_id))
    assert 0 < final_stream_ttl <= rm._COMPLETED_TTL_SECONDS


async def test_viewer_heartbeats_through_an_idle_active_run(fake_run_redis, monkeypatch) -> None:
    """A run that sits silent between events (a slow LLM call or tool) must
    keep the viewer's socket warm. The viewer emits an SSE keepalive on each
    idle poll so a reverse proxy / browser never idle-closes the stream and
    strands the live transcript on "Running" while the run is still going."""
    # Shrink the blocking-read window so the idle branch runs promptly under
    # fakeredis (which honours BLOCK) instead of waiting the full 2s.
    monkeypatch.setattr(rm, "_VIEWER_BLOCK_MS", 50)
    manager = RunManager()
    conversation_id = uuid.uuid4()
    gate = asyncio.Event()

    async def session(publish) -> None:
        publish("event: a\ndata: {}\n\n")
        await gate.wait()  # active but emits nothing: the idle window
        publish("event: b\ndata: {}\n\n")

    await manager.start(conversation_id, session)

    seen: list[str] = []

    async def view() -> None:
        async for event in manager.viewer(conversation_id):
            seen.append(event)

    viewer_task = asyncio.create_task(view())
    await asyncio.sleep(0.3)  # let the viewer replay "a" then spin idle a few times
    assert rm._VIEWER_HEARTBEAT in seen  # keepalive flowed during the silent gap
    gate.set()  # let the run emit "b" and finish
    await asyncio.wait_for(viewer_task, timeout=5)

    # Heartbeats are transport-only: the real events still arrive, in order.
    real = [event for event in seen if event != rm._VIEWER_HEARTBEAT]
    assert real == [
        "event: a\ndata: {}\n\n",
        "event: b\ndata: {}\n\n",
        "event: done\ndata: {}\n\n",
    ]


async def test_viewer_reports_orphaned_run_without_inventing_cause(
    fake_run_redis,
) -> None:
    """An orphaned run must end visibly without claiming an unproven restart."""
    manager = RunManager()
    conversation_id = uuid.uuid4()
    client = await rm.get_redis()
    # Simulate an orphaned run: events streamed, no terminal marker, active
    # flag already expired (owner died and its heartbeat stopped).
    await client.xadd(
        rm._stream_key(conversation_id),
        {"data": 'event: tool_start\ndata: {"tool": "query"}\n\n'},
    )

    events = [event async for event in manager.viewer(conversation_id)]

    assert any("stopped reporting progress" in event for event in events)
    assert any("server restart was not confirmed" in event.lower() for event in events)
    assert all("(server restart)" not in event.lower() for event in events)
    assert any(event.startswith("event: error") for event in events)
    assert any(event.startswith("event: done") for event in events)
    assert any('"code": "run_interrupted"' in event for event in events)


async def test_viewer_with_empty_stream_closes_silently(fake_run_redis) -> None:
    """No events ever streamed (expired stream, unknown conversation): the
    viewer closes without fabricating an interruption."""
    manager = RunManager()
    events = [event async for event in manager.viewer(uuid.uuid4())]
    assert events == []


async def test_a_stopping_server_waits_until_its_turns_are_saved(fake_run_redis) -> None:
    manager = RunManager()
    conversation_id = uuid.uuid4()
    order: list[str] = []

    async def session(publish) -> None:
        try:
            await asyncio.sleep(60)
        finally:
            assert manager.closing
            await asyncio.sleep(0.05)
            order.append("saved")

    async def released() -> None:
        assert await manager.is_active(conversation_id) is False
        order.append("released")

    await manager.start(conversation_id, session, on_released=released)
    await asyncio.sleep(0.05)
    await asyncio.wait_for(manager.shutdown(), timeout=5)

    assert order == ["saved", "released"]


async def test_a_stopping_server_with_nothing_running_stops_at_once() -> None:
    manager = RunManager()
    await asyncio.wait_for(manager.shutdown(), timeout=1)
    assert manager.closing
