"""Run a reader in a killable, bounded subprocess."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

logger = logging.getLogger(__name__)


class ReaderProcessError(RuntimeError):
    """The isolated reader did not return a complete bounded response."""


class ReaderLimitError(ReaderProcessError):
    """The reader request or response exceeds its byte budget."""


class ReaderResponseLimitError(ReaderLimitError):
    """The isolated reader returned more than the allowed bytes."""


async def _settle(task: asyncio.Task):
    """Finish cleanup even if the caller is cancelled repeatedly."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


async def _stop(process: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    await process.wait()


async def run_reader_process(
    module: str,
    payload: bytes,
    *,
    timeout_seconds: int,
    max_response_bytes: int,
    script: bool = False,
) -> bytes:
    """Run one child with an independent wall clock and bounded response.

    GNU timeout runs outside the event loop, so an event-loop stall cannot
    leave a database query or CPU-bound reader alive past the deadline. The
    child and watchdog own a process group that is killed on task cancellation.
    """
    if timeout_seconds <= 0 or max_response_bytes <= 0:
        raise ValueError("reader process limits must be positive")
    launch = asyncio.create_task(
        asyncio.create_subprocess_exec(
            "timeout",
            "--signal=KILL",
            str(timeout_seconds),
            sys.executable,
            *([] if script else ["-m"]),
            module,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    )
    try:
        process = await asyncio.shield(launch)
    except BaseException:
        try:
            process = await _settle(launch)
        except Exception:
            logger.exception("Reader failed during cancellation")
        else:
            await _settle(asyncio.create_task(_stop(process)))
        raise

    async def communicate() -> bytes:
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(payload)
        await process.stdin.drain()
        process.stdin.close()
        result = bytearray()
        while True:
            block = await process.stdout.read(min(65536, max_response_bytes + 1 - len(result)))
            if not block:
                break
            result.extend(block)
            if len(result) > max_response_bytes:
                raise ReaderResponseLimitError("Reader response exceeds its byte budget.")
        if await process.wait() != 0:
            raise ReaderProcessError("Reader stopped or exceeded its time limit.")
        return bytes(result)

    try:
        return await asyncio.wait_for(communicate(), timeout_seconds + 2)
    except BaseException:
        await _settle(asyncio.create_task(_stop(process)))
        raise
