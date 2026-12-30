"""Cross-worker registry of active research runs, backed by Redis.

A research run used to live inside the SSE response generator: closing
the connection (a page reload) cancelled the agent loop mid-work and
lost everything not yet persisted. The loop now runs as a detached
``asyncio.Task`` that publishes its SSE-encoded events to a Redis Stream
and runs its own persistence in ``finally`` — so it completes whether or
not a client is listening. The HTTP connection becomes a *viewer* that
replays the stream and tails new entries.

Redis (not in-process state) is the backbone because the API runs
multiple uvicorn workers: a run started by the POST on worker A must be
reattachable by a reload's GET that the load balancer routes to worker
B. The run task itself stays on its starting worker (a live Python
coroutine cannot migrate), but its event buffer, active flag, and the
per-user run set all live in Redis, so every worker sees the same state.

Keys (all under the shared Redis instance, same one steering uses):
- ``run:stream:{conversation_id}``  Stream of SSE events (+ terminal marker)
- ``run:active:{conversation_id}``  Presence flag; ``SET NX`` is the
  atomic cross-worker concurrent-start guard. The value names the owning
  host, so the deploy gate holds back only the API replica running the turn,
  and the turn, so only that turn renews or removes it.
- ``run:user:{user_id}``           Set of the user's active conversations,
  for the per-user concurrency cap.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Optional

import redis.asyncio as aioredis

import backend.core.clients.redis as redis_client
from backend.api.research.run_ownership import RunOwnership
from backend.config import settings
from backend.core.conversation_runtime import conversation_runtime_key
from backend.core.io.sse import format_sse
from backend.core.ops.drain_lease import holder_tag
from backend.core.ops.native_memory import release_native_memory

logger = logging.getLogger(__name__)

_USER_RUNS_PREFIX = "run:user:"
# An explicit user "stop" sets this flag; the owning worker (the only one
# holding the live task) watches for it and cancels the run. Cross-worker by
# design: a stop POST routed to a different worker than the one running the
# task still lands. Distinct from a closed viewer, which never cancels the run.

# Marker entry that tells a viewer the run has ended and it should stop.
_TERMINAL = "\x00__terminal__"
# Sentinel pushed onto the in-process bridge queue to end the drain task.
_DRAIN_SENTINEL = object()

# Heartbeat TTL on the active flag and the in-flight stream. A dedicated
# ownership thread (``run_ownership``) refreshes these every _HEARTBEAT_INTERVAL_SECONDS
# independent of event cadence, so liveness does not depend on LLM/tool
# gaps: three missed refreshes means the owning worker is gone (SIGKILL,
# deploy restart) and never reached its cleanup ``finally``. Keeping this
# tight bounds how long a dead run holds its conversation hostage — at the
# previous 600s a deploy restart left the UI stuck on a phantom "Running"
# turn for 10 minutes with Stop unable to free it (no owner to act on the
# cancel flag).
_HEARTBEAT_TTL_SECONDS = 90
# After a run finishes cleanly, keep its stream this long so a reload
# within the window can still replay it (the persisted message is
# authoritative for the final answer; this is live-progress continuity).
_COMPLETED_TTL_SECONDS = 300
# Cap the stream length so a pathological run cannot grow Redis without
# bound; trims oldest entries (only affects a late reattacher's view of
# early progress, never the persisted result).
_STREAM_MAXLEN = 20_000
# Most concurrent runs one user may hold across conversations.
_MAX_RUNS_PER_USER = 8

# Viewer poll cadence: real Redis blocks server-side for the window;
# fakeredis (and any client that ignores BLOCK) returns immediately, so
# the small sleep paces the empty-poll loop instead of hot-spinning.
_VIEWER_BLOCK_MS = 2000
_VIEWER_IDLE_SLEEP = 0.1

# Sent to the viewer on an idle poll (run still active, no new events this
# window). Real events can be minutes apart -- a reasoning-heavy LLM call or a
# slow tool leaves the stream silent that whole time (see
# _HEARTBEAT_TTL_SECONDS). Reverse proxies (nginx proxy_read_timeout) and
# browsers idle-close a silent event-stream, which freezes the live transcript
# mid-turn even though the detached run finishes and persists normally. An SSE
# comment keeps bytes flowing without surfacing a client event: the leading
# ":" is ignored by the EventSource spec and by our fetch-stream parser
# (researchStreamPump.ts acts only on "event: "/"data: " lines).
_VIEWER_HEARTBEAT = ": keepalive\n\n"

# How often the owning worker polls Redis for a cross-worker cancel request.
_CANCEL_POLL_SECONDS = 0.25
# After a cancel is requested, let the loop stop cooperatively (break at its
# next event boundary and run its own persistence) for this long before
# hard-aborting the task. Codex does the same: cooperative first, then abort.
_CANCEL_GRACE_SECONDS = 8.0
# How long a stopping server waits for its cut-off turns to save themselves.
_SHUTDOWN_SECONDS = 20.0
# Refresh active ownership independently of streamed events. LLM and tool calls
# can be silent for minutes, so event-driven expiry is not a reliable liveness
# signal and can release the cross-worker start guard while work is still live.
_HEARTBEAT_INTERVAL_SECONDS = 30.0


# Run lifecycle state is keyed by conversation alone, never by branch.
#
# ``branch_mutable_key`` exists to separate state derived from *inherited*
# asset ids -- ids that legitimately exist in Main and in a branch at the same
# time, where two live values must not collide. A conversation is not
# inherited: it lives in exactly one scope, and an agent checking out a branch
# *moves* it there (see ``_create_and_checkout_branch``).
#
# Namespacing these keys by branch therefore changed the key out from under a
# live run. The agent would start a turn on Main, register
# ``run:active:main:<conversation>``, check out a branch mid-turn, and the UI
# -- now on that branch -- would compute ``run:active:<branch>:<conversation>``
# and find nothing. Every attach returned 404, so the client fell back to
# rendering history while the run went on working, invisibly, behind a key
# nobody would look under again. The conversation id is globally unique, so
# the namespace bought no isolation and cost exactly this.
def _stream_key(conversation_id: uuid.UUID) -> str:
    return conversation_runtime_key("run:stream", conversation_id)


def _active_key(conversation_id: uuid.UUID) -> str:
    return conversation_runtime_key("run:active", conversation_id)


def _user_key(user_id: uuid.UUID) -> str:
    return f"{_USER_RUNS_PREFIX}{user_id}"


def _cancel_key(conversation_id: uuid.UUID) -> str:
    return conversation_runtime_key("run:cancel", conversation_id)


_redis: Optional[aioredis.Redis] = None


async def get_redis() -> aioredis.Redis:
    """Process-local async Redis client (monkeypatched in tests)."""
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


def _renewal_redis():
    """The client the ownership thread uses (monkeypatched in tests)."""
    return redis_client.get_redis()


class RunManager:
    """Cross-worker run lifecycle over Redis Streams."""

    def __init__(self) -> None:
        # Strong references so detached run tasks are not GC'd mid-flight.
        self._tasks: set[asyncio.Task] = set()
        # Per-conversation cooperative-cancel events for runs on THIS worker,
        # so a same-worker cancel signals instantly instead of waiting for the
        # Redis poll. Cross-worker cancels go through the Redis flag.
        self._cancel_events: dict[uuid.UUID, asyncio.Event] = {}
        self._closing = False

    async def is_active(self, conversation_id: uuid.UUID) -> bool:
        client = await get_redis()
        return bool(await client.exists(_active_key(conversation_id)))

    async def user_at_run_limit(self, user_id: Optional[uuid.UUID]) -> bool:
        if user_id is None:
            return False
        return await self._live_runs(await get_redis(), user_id) >= _MAX_RUNS_PER_USER

    @staticmethod
    async def _live_runs(client: aioredis.Redis, user_id: uuid.UUID) -> int:
        """How many of this person's chats are working now.

        A turn whose process was killed never leaves the set, and the person's
        other turns keep the set alive. Counting it would refuse them new chats
        for as long as they keep working, so it is dropped here.
        """
        chats = await client.smembers(_user_key(user_id))  # type: ignore[misc]
        ended = [
            chat for chat in chats if not await client.exists(_active_key(uuid.UUID(str(chat))))
        ]
        if ended:
            await client.srem(_user_key(user_id), *ended)  # type: ignore[misc]
        return len(chats) - len(ended)

    async def start(
        self,
        conversation_id: uuid.UUID,
        session: Callable[[Callable[[str], None]], Awaitable[None]],
        *,
        user_id: Optional[uuid.UUID] = None,
        cancel_event: Optional[asyncio.Event] = None,
        on_released: Optional[Callable[[], Awaitable[None]]] = None,
    ) -> None:
        """Spawn the agent-loop coroutine as a detached task.

        ``session`` receives a sync ``publish(sse: str)`` callable; it runs
        the loop and its own persistence and returns when the turn is
        recorded. Raises ``RunAlreadyActiveError`` if a run is already
        active for this conversation (atomic ``SET NX`` guard, correct
        across workers) or ``RunLimitExceededError`` at the per-user cap.

        ``cancel_event`` (when given) is the same event the session checks at
        its event boundaries to stop cooperatively; ``cancel`` sets it (and a
        Redis flag) so the run actually halts.

        ``on_released`` runs only after clean teardown removes active
        ownership. It is the safe handoff point for work that may start a
        successor run for the same conversation.
        """
        client = await get_redis()
        token = f"{holder_tag()} turn={uuid.uuid4()}"
        # Atomic cross-worker guard: only one POST can claim a conversation.
        # A live run keeps renewing the claim, while a killed run releases it
        # within one window.
        claimed = await client.set(
            _active_key(conversation_id),
            token,
            nx=True,
            ex=_HEARTBEAT_TTL_SECONDS,
        )
        if not claimed:
            raise RunAlreadyActiveError(conversation_id)
        if user_id is not None:
            # Soft cap: a tiny race could admit one extra; acceptable for a
            # DoS guard. The atomic guard above already prevents the real
            # double-start hazard.
            if await self._live_runs(client, user_id) >= _MAX_RUNS_PER_USER:
                await client.delete(_active_key(conversation_id))
                raise RunLimitExceededError(_MAX_RUNS_PER_USER)
            await client.sadd(_user_key(user_id), str(conversation_id))  # type: ignore[misc]
            await client.expire(_user_key(user_id), _HEARTBEAT_TTL_SECONDS)
        # Fresh stream + cancel flag: drop any leftover from a prior run so a
        # stale stop can't instantly kill this one.
        await client.delete(_stream_key(conversation_id))
        await client.delete(_cancel_key(conversation_id))

        cancel_event = cancel_event or asyncio.Event()
        self._cancel_events[conversation_id] = cancel_event
        task = asyncio.create_task(
            self._run(
                client,
                conversation_id,
                token,
                session,
                user_id,
                cancel_event,
                on_released,
            )
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(
        self,
        client: aioredis.Redis,
        conversation_id: uuid.UUID,
        token: str,
        session: Callable[[Callable[[str], None]], Awaitable[None]],
        user_id: Optional[uuid.UUID],
        cancel_event: asyncio.Event,
        on_released: Optional[Callable[[], Awaitable[None]]],
    ) -> None:
        stream = _stream_key(conversation_id)
        cancel_flag = _cancel_key(conversation_id)
        # The loop publishes synchronously (it is not redis-aware); a
        # bridge queue hands events to an async drain that does the
        # Redis I/O, so event production never blocks on Redis.
        bridge: asyncio.Queue = asyncio.Queue()

        def publish(sse: str) -> None:
            bridge.put_nowait(sse)

        async def drain() -> None:
            while True:
                item = await bridge.get()
                if item is _DRAIN_SENTINEL:
                    break
                try:
                    # One round-trip: append the event and keep the replay
                    # buffer alive. Run ownership has its own heartbeat below.
                    pipe = client.pipeline(transaction=False)
                    pipe.xadd(stream, {"data": item}, maxlen=_STREAM_MAXLEN, approximate=True)
                    pipe.expire(stream, _HEARTBEAT_TTL_SECONDS)
                    await pipe.execute()
                except Exception:  # noqa: BLE001 - never let Redis kill the run
                    logger.exception("run event publish failed (conv=%s)", conversation_id)

        async def watch_cancel(loop: asyncio.Task) -> None:
            # Cross-worker stop: poll the Redis cancel flag (set by cancel() on
            # any worker). Trip the cooperative event first so the loop exits
            # at an event boundary and runs its own persistence; hard-abort the
            # task only if it is still going after the grace window (e.g. stuck
            # in a long tool call with no event boundaries to break on).
            try:
                while not loop.done():
                    requested = cancel_event.is_set()
                    if not requested:
                        try:
                            requested = bool(await client.exists(cancel_flag))
                        except Exception:  # noqa: BLE001
                            # A transient Redis failure must not permanently
                            # disable cancellation for the rest of this run.
                            logger.exception(
                                "run cancellation poll failed (conv=%s)",
                                conversation_id,
                            )
                            await asyncio.sleep(_CANCEL_POLL_SECONDS)
                            continue
                    if requested:
                        cancel_event.set()
                        deadline = _CANCEL_GRACE_SECONDS
                        while deadline > 0 and not loop.done():
                            await asyncio.sleep(_CANCEL_POLL_SECONDS)
                            deadline -= _CANCEL_POLL_SECONDS
                        if not loop.done():
                            loop.cancel()
                        return
                    await asyncio.sleep(_CANCEL_POLL_SECONDS)
            except asyncio.CancelledError:
                return

        async def _invoke_session() -> None:
            await session(publish)

        drain_task = asyncio.create_task(drain())
        loop_task: asyncio.Task = asyncio.create_task(_invoke_session())
        watcher = asyncio.create_task(watch_cancel(loop_task))
        running_loop = asyncio.get_running_loop()
        ownership = RunOwnership(
            _renewal_redis(),
            key=_active_key(conversation_id),
            token=token,
            companions=[stream, *([_user_key(user_id)] if user_id is not None else [])],
            ttl_seconds=_HEARTBEAT_TTL_SECONDS,
            interval_seconds=_HEARTBEAT_INTERVAL_SECONDS,
            on_lost=lambda: running_loop.call_soon_threadsafe(loop_task.cancel),
        )
        ownership.start()
        try:
            await loop_task
        except asyncio.CancelledError:
            if cancel_event.is_set():
                # Our own stop hard-aborted the loop past the grace window.
                logger.info("research run cancelled (conv=%s)", conversation_id)
            elif ownership.lost:
                logger.error("research run stopped for another (conv=%s)", conversation_id)
            else:
                # The _run task itself was cancelled (graceful worker
                # shutdown): stop the loop, let the finally flush + mark
                # terminal below, then propagate the shutdown.
                loop_task.cancel()
                with contextlib.suppress(BaseException):
                    await loop_task
                raise
        except Exception:  # noqa: BLE001 - a run failure must not crash the worker
            logger.exception("research run failed (conversation=%s)", conversation_id)
        finally:
            watcher.cancel()
            ownership.stop()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
            if self._cancel_events.get(conversation_id) is cancel_event:
                del self._cancel_events[conversation_id]
            bridge.put_nowait(_DRAIN_SENTINEL)
            # Shield so a cancellation (graceful worker shutdown) still
            # flushes buffered events and writes the terminal marker
            # rather than stranding viewers on a heartbeat-length poll.
            try:
                await asyncio.shield(drain_task)
            except asyncio.CancelledError:
                await drain_task
            released = False
            if not ownership.lost:
                # Otherwise the stream, the flags and the user's slot are the
                # other turn's to end.
                try:
                    await client.xadd(stream, {"data": _TERMINAL})
                    await client.expire(stream, _COMPLETED_TTL_SECONDS)
                    await asyncio.to_thread(ownership.release)
                    await client.delete(cancel_flag)
                    if user_id is not None:
                        await client.srem(_user_key(user_id), str(conversation_id))  # type: ignore[misc]
                    released = True
                except Exception:  # noqa: BLE001
                    logger.exception("run teardown failed (conv=%s)", conversation_id)
            if released and on_released is not None:
                try:
                    await on_released()
                except Exception:  # noqa: BLE001 - teardown must stay terminal
                    logger.exception("post-release run handoff failed (conv=%s)", conversation_id)
            # A turn that read tables and pictures leaves hundreds of megabytes
            # freed but still held, and a few of those reach the container's limit.
            await asyncio.to_thread(release_native_memory)

    @property
    def closing(self) -> bool:
        """This process is going away, so a turn that ends now was cut off."""
        return self._closing

    async def shutdown(self) -> None:
        """Cut every turn off and wait until each has saved itself.

        A stopping server calls this while its database and Redis still work.
        Without it a turn ends with the process, and nothing it did since its
        last checkpoint is kept.
        """
        self._closing = True
        running = [task for task in self._tasks if not task.done()]
        for task in running:
            task.cancel()
        if running:
            await asyncio.wait(running, timeout=_SHUTDOWN_SECONDS)

    async def cancel(self, conversation_id: uuid.UUID) -> bool:
        """Request an explicit stop of an active run. Returns whether one was
        active. Idempotent.

        Trips this worker's cooperative-cancel event immediately when the run
        is local, and always sets a Redis flag so the owning worker (which may
        be a different one) cancels its task. The run's own teardown clears the
        active flag and writes the terminal marker, so a new turn can start
        right after.
        """
        client = await get_redis()
        was_active = bool(await client.exists(_active_key(conversation_id)))
        local = self._cancel_events.get(conversation_id)
        if local is not None:
            local.set()
        await client.set(_cancel_key(conversation_id), "1", ex=_HEARTBEAT_TTL_SECONDS)
        return was_active or local is not None

    async def viewer(self, conversation_id: uuid.UUID) -> AsyncIterator[str]:
        """Replay the stream then tail it until the run's terminal marker.

        Every run the viewer sees to its end carries a ``done`` event: the
        run's own (persistence events such as ``assistant_message`` follow
        it), or one added here when the run ended without one (stopped, or
        its loop failed). A client can then tell a
        finished run from a stream the network cut, and reconnect only for
        the latter.
        """
        client = await get_redis()
        stream = _stream_key(conversation_id)
        last_id = "0"
        saw_inactive = False
        saw_done = False
        while True:
            entries = await client.xread({stream: last_id}, block=_VIEWER_BLOCK_MS, count=500)
            if not entries:
                # No new events this window. Stop once the run is over and
                # the stream is fully drained; otherwise keep tailing, and
                # emit a heartbeat so the socket never idles long enough for a
                # proxy or browser to close it during a silent LLM/tool gap.
                if not await client.exists(_active_key(conversation_id)):
                    if not saw_inactive:
                        # Teardown writes the terminal marker BEFORE deleting
                        # the active flag, but our last read may predate the
                        # marker: poll once more so a cleanly finished run
                        # drains its marker instead of being mislabeled
                        # interrupted.
                        saw_inactive = True
                        continue
                    if last_id != "0":
                        # The active flag lapsed without a terminal marker.
                        # That proves only that ownership stopped reporting;
                        # it does not distinguish a process death, lease loss,
                        # or infrastructure interruption. Tell the viewer what
                        # is known without fabricating a server restart.
                        yield format_sse(
                            "error",
                            {
                                "message": (
                                    "The run stopped reporting progress before "
                                    "it finished. A server restart was not "
                                    "confirmed. If this conversation has an "
                                    "active goal, it will resume automatically; "
                                    "otherwise retry once."
                                ),
                                # The chat shows this as an interrupted turn
                                # whose Retry resumes the saved checkpoint.
                                "code": "run_interrupted",
                            },
                        )
                        yield format_sse("done", {})
                    return
                yield _VIEWER_HEARTBEAT
                await asyncio.sleep(_VIEWER_IDLE_SLEEP)
                continue
            for _stream_name, items in entries:
                for entry_id, fields in items:
                    last_id = entry_id
                    data = fields.get("data", "")
                    if data == _TERMINAL:
                        if not saw_done:
                            yield format_sse("done", {})
                        return
                    saw_done = saw_done or data.startswith("event: done\n")
                    yield data


class RunAlreadyActiveError(RuntimeError):
    def __init__(self, conversation_id: uuid.UUID):
        super().__init__(f"a run is already active for conversation {conversation_id}")
        self.conversation_id = conversation_id


class RunLimitExceededError(RuntimeError):
    def __init__(self, limit: int):
        super().__init__(f"user already has {limit} concurrent runs in progress")
        self.limit = limit


#: Process-wide handle; the run tasks live here, the state lives in Redis.
run_manager = RunManager()
