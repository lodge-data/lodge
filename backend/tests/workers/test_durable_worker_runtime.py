from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.workers import runtime

pytestmark = pytest.mark.unit


def test_durable_coroutines_share_one_running_loop_across_actor_threads() -> None:
    shared_lock = asyncio.Lock()

    async def run() -> tuple[int, int]:
        running_loop = asyncio.get_running_loop()
        assert runtime.get_loop() is running_loop
        async with shared_lock:
            await asyncio.sleep(0.01)
            return id(running_loop), threading.get_ident()

    with ThreadPoolExecutor(max_workers=3) as actors:
        results = list(actors.map(lambda _index: runtime.run_durable_coroutine(run()), range(3)))

    assert len({loop_id for loop_id, _thread_id in results}) == 1
    assert len({thread_id for _loop_id, thread_id in results}) == 1
